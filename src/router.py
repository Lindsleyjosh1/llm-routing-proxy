"""Request router — model-based routing + quality gate dispatch."""

import json
import logging
import time
from typing import Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from src.circuit_breaker import CircuitBreaker, CircuitOpenError
from src.config import (
    ANTHROPIC_API_KEY,
    AUTO_TRIAGE_ALIAS,
    AUTO_TRIAGE_ENABLED,
    FALLBACK_MODEL,
    OPENROUTER_API_KEY,
    QUALITY_GATE_ENABLED,
    QUALITY_GATE_THRESHOLD,
    is_cheap_model,
    resolve_direct_model,
)
from src.metrics import record_circuit_breaker_event, record_request
from src.providers.anthropic import AnthropicProvider
from src.providers.openrouter import OpenRouterProvider
from src.quality_gate import process_with_quality_gate
from src.schemas import ChatRequest
from src.triage import triage_request

logger = logging.getLogger("proxy.router")

# Module-level circuit breaker instance (initialized when providers are set)
_circuit_breaker = CircuitBreaker(name="openrouter")

# Provider instances (set by main.py lifespan)
_anthropic: AnthropicProvider | None = None
_openrouter: OpenRouterProvider | None = None


def init_providers(anthropic: AnthropicProvider, openrouter: OpenRouterProvider):
    global _anthropic, _openrouter
    _anthropic = anthropic
    _openrouter = openrouter


def providers_ready() -> bool:
    """Check whether provider instances have been initialized."""
    return _anthropic is not None and _openrouter is not None


def _extract_anthropic_api_key(headers: dict[str, str]) -> str:
    """Resolve client/provider key precedence for Anthropic-bound calls."""
    normalized = {k.lower(): v for k, v in headers.items()}
    return (
        normalized.get("x-anthropic-api-key")
        or normalized.get("x-api-key")
        or ANTHROPIC_API_KEY
    )


def _extract_profile(headers: dict[str, str]) -> str | None:
    """Best-effort profile extraction for policy-aware auto-triage."""
    normalized = {k.lower(): v for k, v in headers.items()}
    profile = (
        normalized.get("x-profile")
        or normalized.get("x-user-profile")
        or normalized.get("x-openclaw-profile")
    )
    if not profile:
        return None
    return profile.strip().lower() or None


def _extract_budget_spend_pct(headers: dict[str, str]) -> float | None:
    """Optional budget utilization hint from request headers."""
    normalized = {k.lower(): v for k, v in headers.items()}
    for header_name in (
        "x-budget-spend-percent",
        "x-budget-used-percent",
        "x-budget-utilization",
    ):
        value = normalized.get(header_name)
        if value is None:
            continue
        try:
            return float(value)
        except ValueError:
            continue
    return None


def _triage_record_kwargs(triage_meta: dict[str, Any] | None) -> dict[str, Any]:
    return triage_meta or {}


def _wrap_stream_with_metrics(
    streaming_response: StreamingResponse,
    *,
    model_requested: str,
    model_used: str,
    provider: str,
    start_time: float,
    triage_meta: dict[str, Any] | None = None,
) -> StreamingResponse:
    """Wrap a StreamingResponse to capture usage metrics from SSE events.

    Parses message_start (input_tokens) and message_delta (output_tokens)
    events from the Anthropic SSE stream, then records metrics after the
    stream completes.
    """
    original_iterator = streaming_response.body_iterator
    input_tokens = 0
    output_tokens = 0
    stop_reason = None
    buffer = b""

    async def metrics_wrapper():
        nonlocal input_tokens, output_tokens, stop_reason, buffer

        async for chunk in original_iterator:
            # Pass chunk through to client unchanged
            yield chunk

            # Accumulate bytes for SSE parsing
            if isinstance(chunk, bytes):
                buffer += chunk
            else:
                buffer += chunk.encode("utf-8")

            # Process complete lines
            while b"\n" in buffer:
                line, buffer = buffer.split(b"\n", 1)
                line_str = line.decode("utf-8", errors="replace").strip()

                if not line_str.startswith("data: "):
                    continue

                data_str = line_str[6:]
                if data_str == "[DONE]":
                    continue

                try:
                    data = json.loads(data_str)
                    event_type = data.get("type", "")

                    if event_type == "message_start":
                        msg = data.get("message", {})
                        usage = msg.get("usage", {})
                        input_tokens = usage.get("input_tokens", 0)

                    elif event_type == "message_delta":
                        usage = data.get("usage", {})
                        output_tokens = usage.get("output_tokens", 0)
                        delta = data.get("delta", {})
                        stop_reason = delta.get("stop_reason", stop_reason)
                except (json.JSONDecodeError, KeyError):
                    pass

        # Stream complete — record metrics
        latency = int((time.monotonic() - start_time) * 1000)
        await record_request(
            model_requested=model_requested,
            model_used=model_used,
            provider=provider,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=latency,
            stop_reason=stop_reason,
            **_triage_record_kwargs(triage_meta),
        )

    return StreamingResponse(
        metrics_wrapper(),
        media_type=streaming_response.media_type,
    )


async def route_inference(request_data: ChatRequest, headers: dict[str, str]) -> Any:
    """Route a chat request to the appropriate provider."""
    model_requested = request_data.model
    routing_request = request_data
    stream = bool(request_data.stream)
    triage_meta: dict[str, Any] | None = None

    # Extract provider key only (never proxy auth token)
    anthropic_api_key = _extract_anthropic_api_key(headers)

    if model_requested == AUTO_TRIAGE_ALIAS:
        if not AUTO_TRIAGE_ENABLED:
            raise HTTPException(
                status_code=400,
                detail=f"{AUTO_TRIAGE_ALIAS} is disabled in config",
            )

        profile = _extract_profile(headers)
        budget_spend_pct = _extract_budget_spend_pct(headers)
        decision = triage_request(
            request_data,
            profile=profile,
            cheap_circuit_open=_circuit_breaker.is_open,
            budget_spend_pct=budget_spend_pct,
        )
        triage_meta = {
            "triage_score": decision.score,
            "triage_complexity": decision.complexity,
            "triage_signals": decision.signals,
            "triage_model_selected": decision.model_selected,
            "triage_capped": decision.capped,
            "triage_capped_reason": decision.capped_reason,
        }
        routing_request = request_data.model_copy(update={"model": decision.model_selected})
        logger.info(
            "Auto-triage: score=%s complexity=%s selected=%s capped=%s reason=%s profile=%s",
            decision.score,
            decision.complexity,
            decision.model_selected,
            decision.capped,
            decision.capped_reason,
            profile,
        )

    resolved_model = resolve_direct_model(routing_request.model)
    if resolved_model != routing_request.model:
        routing_request = routing_request.model_copy(update={"model": resolved_model})

    model_routed = routing_request.model
    model_requested_override = (
        model_requested if model_requested != model_routed else None
    )

    logger.info(
        "Routing: requested_model=%s routed_model=%s stream=%s",
        model_requested,
        model_routed,
        stream,
    )

    if is_cheap_model(model_routed):
        return await _route_cheap(
            routing_request,
            anthropic_api_key,
            stream,
            model_requested_override=model_requested_override,
            triage_meta=triage_meta,
        )
    else:
        return await _route_direct(
            routing_request,
            anthropic_api_key,
            stream,
            model_requested_override=model_requested_override,
            triage_meta=triage_meta,
        )


async def _route_direct(
    request_data: ChatRequest,
    api_key: str,
    stream: bool,
    *,
    model_requested_override: str | None = None,
    triage_meta: dict[str, Any] | None = None,
) -> Any:
    """Direct pass-through to Anthropic."""
    if not _anthropic:
        raise HTTPException(status_code=500, detail="Anthropic provider not initialized")

    model_requested = model_requested_override or request_data.model
    start = time.monotonic()
    try:
        result = await _anthropic.call(request_data, stream=stream, api_key=api_key)
        latency = int((time.monotonic() - start) * 1000)

        if stream and isinstance(result, StreamingResponse):
            # Wrap streaming response to capture usage from SSE events
            return _wrap_stream_with_metrics(
                result,
                model_requested=model_requested,
                model_used=request_data.model,
                provider="anthropic",
                start_time=start,
                triage_meta=triage_meta,
            )

        # Record metrics for non-streaming
        if isinstance(result, dict):
            usage = result.get("usage", {})
            await record_request(
                model_requested=model_requested,
                model_used=result.get("model", request_data.model),
                provider="anthropic",
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
                latency_ms=latency,
                stop_reason=result.get("stop_reason"),
                **_triage_record_kwargs(triage_meta),
            )

        return result
    except Exception as e:
        latency = int((time.monotonic() - start) * 1000)
        await record_request(
            model_requested=model_requested,
            model_used=request_data.model,
            provider="anthropic",
            latency_ms=latency,
            error=str(e),
            **_triage_record_kwargs(triage_meta),
        )
        raise HTTPException(status_code=502, detail=f"Anthropic error: {e}")


async def _route_cheap(
    request_data: ChatRequest,
    anthropic_api_key: str,
    stream: bool,
    *,
    model_requested_override: str | None = None,
    triage_meta: dict[str, Any] | None = None,
) -> Any:
    """Route through quality gate with circuit breaker protection."""
    if not _openrouter or not _anthropic:
        raise HTTPException(status_code=500, detail="Providers not initialized")

    # Fix 1: capture original model before any fallback mutations
    original_model = model_requested_override or request_data.model

    if not OPENROUTER_API_KEY:
        logger.warning("No OpenRouter key — falling back to direct Anthropic")
        fallback_req = request_data.model_copy(update={"model": FALLBACK_MODEL})
        return await _route_direct(
            fallback_req,
            anthropic_api_key,
            stream,
            model_requested_override=original_model,
            triage_meta=triage_meta,
        )

    # Check circuit breaker
    if _circuit_breaker.is_open:
        logger.warning("Circuit breaker OPEN — skipping cheap model, direct Anthropic")
        await record_circuit_breaker_event("openrouter", "rejected")
        fallback_req = request_data.model_copy(update={"model": FALLBACK_MODEL})
        return await _route_direct(
            fallback_req,
            anthropic_api_key,
            stream,
            model_requested_override=original_model,
            triage_meta=triage_meta,
        )

    if not QUALITY_GATE_ENABLED:
        # No quality gate — just call OpenRouter directly
        start = time.monotonic()
        try:
            result = await _circuit_breaker.call(
                lambda: _openrouter.call(request_data, stream=stream)
            )
            latency = int((time.monotonic() - start) * 1000)

            if stream and isinstance(result, StreamingResponse):
                return _wrap_stream_with_metrics(
                    result,
                    model_requested=original_model,
                    model_used=request_data.model,
                    provider="openrouter",
                    start_time=start,
                    triage_meta=triage_meta,
                )

            # Record metrics for non-streaming
            if isinstance(result, dict):
                usage = result.get("usage", {})
                await record_request(
                    model_requested=original_model,
                    model_used=result.get("model", original_model),
                    provider="openrouter",
                    input_tokens=usage.get("input_tokens", 0),
                    output_tokens=usage.get("output_tokens", 0),
                    latency_ms=latency,
                    stop_reason=result.get("stop_reason"),
                    **_triage_record_kwargs(triage_meta),
                )

            return result
        except CircuitOpenError:
            fallback_req = request_data.model_copy(update={"model": FALLBACK_MODEL})
            return await _route_direct(
                fallback_req,
                anthropic_api_key,
                stream,
                model_requested_override=original_model,
                triage_meta=triage_meta,
            )
        except Exception as e:
            logger.warning(f"OpenRouter failed: {e}")
            fallback_req = request_data.model_copy(update={"model": FALLBACK_MODEL})
            return await _route_direct(
                fallback_req,
                anthropic_api_key,
                stream,
                model_requested_override=original_model,
                triage_meta=triage_meta,
            )

    # Quality gate path
    try:
        # Create a fallback provider that uses the client's API key
        class _FallbackAnthropicWrapper:
            """Thin wrapper to inject the client's API key into fallback calls."""

            async def call(self, req, *, stream=False):
                fallback_req = req.model_copy(update={"model": FALLBACK_MODEL})
                return await _route_direct(
                    fallback_req,
                    anthropic_api_key,
                    stream,
                    model_requested_override=original_model,
                    triage_meta=triage_meta,
                )

        response, meta = await _circuit_breaker.call(
            lambda: process_with_quality_gate(
                request_data,
                _openrouter,
                _FallbackAnthropicWrapper(),
                threshold=QUALITY_GATE_THRESHOLD,
            )
        )

        # Record metrics
        if meta.get("escalated"):
            # Record cheap attempt
            cheap_usage = meta.get("cheap_usage", {})
            await record_request(
                model_requested=original_model,
                model_used=meta.get("cheap_model", "unknown"),
                provider="openrouter",
                input_tokens=cheap_usage.get("input_tokens", 0),
                output_tokens=cheap_usage.get("output_tokens", 0),
                latency_ms=meta.get("cheap_latency_ms", 0),
                quality_score=meta.get("quality_score"),
                quality_issues=meta.get("quality_issues"),
                escalated=True,
                **_triage_record_kwargs(triage_meta),
            )
        else:
            cheap_usage = meta.get("cheap_usage", {})
            await record_request(
                model_requested=original_model,
                model_used=meta.get("cheap_model", "unknown"),
                provider="openrouter",
                input_tokens=cheap_usage.get("input_tokens", 0),
                output_tokens=cheap_usage.get("output_tokens", 0),
                latency_ms=meta.get("cheap_latency_ms", 0),
                quality_score=meta.get("quality_score"),
                quality_issues=meta.get("quality_issues"),
                escalated=False,
                **_triage_record_kwargs(triage_meta),
            )

        return response

    except CircuitOpenError:
        logger.warning("Circuit breaker tripped during quality gate")
        await record_circuit_breaker_event("openrouter", "tripped")
        fallback_req = request_data.model_copy(update={"model": FALLBACK_MODEL})
        return await _route_direct(
            fallback_req,
            anthropic_api_key,
            stream,
            model_requested_override=original_model,
            triage_meta=triage_meta,
        )

    except Exception as e:
        logger.error(f"Quality gate error: {e}", exc_info=True)
        fallback_req = request_data.model_copy(update={"model": FALLBACK_MODEL})
        return await _route_direct(
            fallback_req,
            anthropic_api_key,
            stream,
            model_requested_override=original_model,
            triage_meta=triage_meta,
        )
