"""Quality Gate — buffer cheap model responses, score, and serve or escalate.

Fixes from prototype:
  - simulate_stream handles tool_use blocks (input_json_delta)
  - Schema validation for tool calls instead of brittle regex
  - No system prompt injection hack
  - Structured logging
"""

import asyncio
import json
import logging
import re
import time
from typing import Any

from fastapi.responses import StreamingResponse

from src.schemas import ChatRequest

logger = logging.getLogger("proxy.quality_gate")


# ── Scoring ──────────────────────────────────────────────────────────


def score_response(response: dict[str, Any]) -> tuple[float, list[str]]:
    """Score an Anthropic-format response from 0.0 to 1.0.

    Returns (score, list_of_issues).
    """
    score = 1.0
    issues: list[str] = []
    content = response.get("content", [])

    if not content:
        issues.append("empty_content")
        return 0.0, issues

    full_text = ""

    for block in content:
        btype = block.get("type")

        if btype == "text":
            full_text += block.get("text", "")

        elif btype == "tool_use":
            # Validate tool_use block structure
            if not block.get("id"):
                score -= 0.4
                issues.append("tool_use_missing_id")
            if not block.get("name"):
                score -= 0.5
                issues.append("tool_use_missing_name")
            tool_input = block.get("input")
            if tool_input is None:
                score -= 0.3
                issues.append("tool_use_missing_input")
            elif not isinstance(tool_input, dict):
                score -= 0.4
                issues.append("tool_use_input_not_dict")

    # XML hallucination check (cheap models invent XML tool syntax)
    if re.search(
        r"<(tool_call|invoke|function_call|FunctionCall|tool_use)\b",
        full_text,
        re.IGNORECASE,
    ):
        score -= 0.6
        issues.append("hallucinated_xml_tags")

    # Hallucinated Anthropic-style XML blocks in text content
    if re.search(
        r"<(antml_invoke|antml_parameter|result|function_response)\b",
        full_text,
        re.IGNORECASE,
    ):
        score -= 0.6
        issues.append("hallucinated_anthropic_xml")

    # Very short response (likely truncated or broken)
    if full_text and len(full_text.strip()) < 5 and not any(
        b.get("type") == "tool_use" for b in content
    ):
        score -= 0.5
        issues.append("too_short")

    return max(0.0, score), issues


# ── Stream simulation ────────────────────────────────────────────────


async def simulate_stream(full_response: dict[str, Any]):
    """Convert a buffered non-streaming response into Anthropic SSE events.

    Handles both text and tool_use content blocks.
    Yields SSE-formatted strings.
    """
    # 1. message_start
    yield _sse("message_start", {
        "type": "message_start",
        "message": {
            "id": full_response.get("id", "msg_simulated"),
            "type": "message",
            "role": full_response.get("role", "assistant"),
            "model": full_response.get("model", "unknown"),
            "usage": full_response.get("usage", {"input_tokens": 0, "output_tokens": 0}),
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
        },
    })
    await asyncio.sleep(0.01)

    # 2. Content blocks
    contents = full_response.get("content", [])
    for idx, block in enumerate(contents):
        btype = block.get("type")

        if btype == "text":
            full_text = block.get("text", "")

            yield _sse("content_block_start", {
                "type": "content_block_start",
                "index": idx,
                "content_block": {"type": "text", "text": ""},
            })

            chunk_size = 20
            for i in range(0, len(full_text), chunk_size):
                chunk = full_text[i : i + chunk_size]
                yield _sse("content_block_delta", {
                    "type": "content_block_delta",
                    "index": idx,
                    "delta": {"type": "text_delta", "text": chunk},
                })

            yield _sse("content_block_stop", {
                "type": "content_block_stop",
                "index": idx,
            })
            await asyncio.sleep(0.01)

        elif btype == "tool_use":
            yield _sse("content_block_start", {
                "type": "content_block_start",
                "index": idx,
                "content_block": {
                    "type": "tool_use",
                    "id": block.get("id", ""),
                    "name": block.get("name", ""),
                    "input": {},
                },
            })

            # Stream the input JSON in chunks
            input_json = json.dumps(block.get("input", {}))
            chunk_size = 40
            for i in range(0, len(input_json), chunk_size):
                chunk = input_json[i : i + chunk_size]
                yield _sse("content_block_delta", {
                    "type": "content_block_delta",
                    "index": idx,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": chunk,
                    },
                })

            yield _sse("content_block_stop", {
                "type": "content_block_stop",
                "index": idx,
            })
            await asyncio.sleep(0.01)

    # 3. message_delta
    yield _sse("message_delta", {
        "type": "message_delta",
        "delta": {
            "stop_reason": full_response.get("stop_reason", "end_turn"),
            "stop_sequence": full_response.get("stop_sequence"),
        },
        "usage": {
            "output_tokens": full_response.get("usage", {}).get("output_tokens", 0),
        },
    })
    await asyncio.sleep(0.01)

    # 4. message_stop
    yield _sse("message_stop", {"type": "message_stop"})


# ── Quality gate process ─────────────────────────────────────────────


async def process_with_quality_gate(
    request_data: ChatRequest,
    cheap_provider,
    fallback_provider,
    *,
    threshold: float = 0.5,
) -> tuple[Any, dict[str, Any]]:
    """Run the quality gate workflow.

    Returns (response, metadata) where metadata includes quality info.
    """
    original_stream = request_data.stream
    meta: dict[str, Any] = {"escalated": False}

    # Force non-streaming for inspection
    request_data.stream = False

    try:
        start = time.monotonic()
        cheap_response = await cheap_provider.call(request_data, stream=False)
        meta["cheap_latency_ms"] = int((time.monotonic() - start) * 1000)

        # Score it
        score, issues = score_response(cheap_response)
        meta["quality_score"] = score
        meta["quality_issues"] = issues
        meta["cheap_model"] = cheap_response.get("model", "unknown")
        meta["cheap_usage"] = cheap_response.get("usage", {})

        logger.info(
            f"Quality gate: score={score:.2f}, issues={issues}, "
            f"model={meta['cheap_model']}"
        )

        if score >= threshold:
            # Pass — serve the cheap response
            if original_stream:
                return (
                    StreamingResponse(
                        _encode_events(simulate_stream(cheap_response)),
                        media_type="text/event-stream",
                    ),
                    meta,
                )
            else:
                return cheap_response, meta

    except Exception as e:
        logger.warning(f"Cheap model failed: {e}")
        meta["cheap_error"] = str(e)

    # Escalate to fallback
    logger.info("Escalating to fallback model")
    meta["escalated"] = True
    request_data.stream = original_stream

    start = time.monotonic()
    fallback_response = await fallback_provider.call(
        request_data, stream=bool(original_stream)
    )
    meta["fallback_latency_ms"] = int((time.monotonic() - start) * 1000)

    return fallback_response, meta


async def _encode_events(event_gen):
    """Wrap the simulate_stream async generator to yield encoded bytes."""
    async for event in event_gen:
        yield event.encode("utf-8")


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"
