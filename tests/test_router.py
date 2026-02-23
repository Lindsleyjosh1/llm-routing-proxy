"""Router behavior tests: key extraction and escalation telemetry."""

from typing import Any

from fastapi.responses import StreamingResponse
import pytest

import src.router as router
from src.schemas import ChatRequest


class DummyAnthropic:
    def __init__(self):
        self.calls: list[dict[str, Any]] = []

    async def call(self, request_data: ChatRequest, *, stream: bool = False, api_key: str | None = None):
        self.calls.append(
            {
                "model": request_data.model,
                "stream": stream,
                "api_key": api_key,
            }
        )
        if stream:
            return _make_anthropic_stream()
        return {
            "id": "msg_fallback",
            "type": "message",
            "role": "assistant",
            "model": request_data.model,
            "content": [{"type": "text", "text": "fallback"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 2, "output_tokens": 1},
        }


class DummyOpenRouter:
    def __init__(self):
        self.calls: list[dict[str, Any]] = []

    async def call(self, request_data: ChatRequest, *, stream: bool = False):
        self.calls.append(
            {
                "model": request_data.model,
                "stream": stream,
            }
        )
        if stream:
            return _make_anthropic_stream()
        return {
            "id": "msg_cheap",
            "type": "message",
            "role": "assistant",
            "model": request_data.model,
            "content": [{"type": "text", "text": "cheap"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }


def _make_anthropic_stream() -> StreamingResponse:
    async def gen():
        yield (
            b'event: message_start\n'
            b'data: {"type":"message_start","message":{"usage":{"input_tokens":11,"output_tokens":0}}}\n\n'
        )
        yield (
            b'event: message_delta\n'
            b'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":7}}\n\n'
        )
        yield b'event: message_stop\ndata: {"type":"message_stop"}\n\n'

    return StreamingResponse(gen(), media_type="text/event-stream")


@pytest.fixture(autouse=True)
def reset_circuit_breaker():
    router._circuit_breaker.reset()


@pytest.mark.asyncio
async def test_route_inference_prefers_x_anthropic_api_key(monkeypatch):
    records = []
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**kwargs):
        records.append(kwargs)

    monkeypatch.setattr(router, "record_request", fake_record_request)

    req = ChatRequest(
        model="claude-sonnet-4-20250514",
        messages=[{"role": "user", "content": "hi"}],
    )
    await router.route_inference(
        req,
        {
            "x-proxy-auth": "proxy-token",
            "x-api-key": "legacy-provider-key",
            "x-anthropic-api-key": "preferred-provider-key",
        },
    )

    assert anthropic.calls[0]["api_key"] == "preferred-provider-key"
    assert records[0]["model_requested"] == "claude-sonnet-4-20250514"


@pytest.mark.asyncio
async def test_route_inference_uses_x_api_key_not_x_proxy_auth(monkeypatch):
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**_kwargs):
        return None

    monkeypatch.setattr(router, "record_request", fake_record_request)

    req = ChatRequest(
        model="claude-sonnet-4-20250514",
        messages=[{"role": "user", "content": "hi"}],
    )
    await router.route_inference(
        req,
        {
            "x-proxy-auth": "proxy-token",
            "x-api-key": "provider-key",
        },
    )

    assert anthropic.calls[0]["api_key"] == "provider-key"


@pytest.mark.asyncio
async def test_escalated_non_stream_records_cheap_and_fallback_metrics(monkeypatch):
    records = []
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**kwargs):
        records.append(kwargs)

    async def fake_process_with_quality_gate(
        request_data: ChatRequest,
        cheap_provider,
        fallback_provider,
        *,
        threshold: float = 0.5,
    ):
        response = await fallback_provider.call(request_data, stream=False)
        return (
            response,
            {
                "escalated": True,
                "cheap_model": "anthropic/claude-3-haiku",
                "cheap_usage": {"input_tokens": 3, "output_tokens": 4},
                "cheap_latency_ms": 12,
                "quality_score": 0.1,
                "quality_issues": ["too_short"],
            },
        )

    monkeypatch.setattr(router, "record_request", fake_record_request)
    monkeypatch.setattr(router, "process_with_quality_gate", fake_process_with_quality_gate)
    monkeypatch.setattr(router, "OPENROUTER_API_KEY", "or-key")
    monkeypatch.setattr(router, "QUALITY_GATE_ENABLED", True)

    req = ChatRequest(
        model="proxy/haiku",
        messages=[{"role": "user", "content": "hi"}],
        stream=False,
    )
    response = await router.route_inference(req, {"x-api-key": "provider-key"})
    assert isinstance(response, dict)

    assert len(records) == 2
    cheap_record = next(r for r in records if r["provider"] == "openrouter")
    fallback_record = next(r for r in records if r["provider"] == "anthropic")

    assert cheap_record["escalated"] is True
    assert cheap_record["model_requested"] == "proxy/haiku"
    assert fallback_record["model_requested"] == "proxy/haiku"
    assert fallback_record["model_used"] == router.FALLBACK_MODEL


@pytest.mark.asyncio
async def test_escalated_stream_records_fallback_metrics_after_stream_consumed(monkeypatch):
    records = []
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**kwargs):
        records.append(kwargs)

    async def fake_process_with_quality_gate(
        request_data: ChatRequest,
        cheap_provider,
        fallback_provider,
        *,
        threshold: float = 0.5,
    ):
        response = await fallback_provider.call(request_data, stream=True)
        return (
            response,
            {
                "escalated": True,
                "cheap_model": "anthropic/claude-3-haiku",
                "cheap_usage": {"input_tokens": 5, "output_tokens": 6},
                "cheap_latency_ms": 15,
                "quality_score": 0.2,
                "quality_issues": ["hallucinated_xml_tags"],
            },
        )

    monkeypatch.setattr(router, "record_request", fake_record_request)
    monkeypatch.setattr(router, "process_with_quality_gate", fake_process_with_quality_gate)
    monkeypatch.setattr(router, "OPENROUTER_API_KEY", "or-key")
    monkeypatch.setattr(router, "QUALITY_GATE_ENABLED", True)

    req = ChatRequest(
        model="proxy/haiku",
        messages=[{"role": "user", "content": "hi"}],
        stream=True,
    )
    response = await router.route_inference(req, {"x-api-key": "provider-key"})

    assert isinstance(response, StreamingResponse)
    assert len(records) == 1
    assert records[0]["provider"] == "openrouter"

    chunks = []
    async for chunk in response.body_iterator:
        chunks.append(chunk)

    assert chunks
    assert len(records) == 2
    fallback_record = next(r for r in records if r["provider"] == "anthropic")
    assert fallback_record["model_requested"] == "proxy/haiku"
    assert fallback_record["input_tokens"] == 11
    assert fallback_record["output_tokens"] == 7


@pytest.mark.asyncio
async def test_auto_triage_low_routes_to_cheap_and_records_triage_metadata(monkeypatch):
    records = []
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**kwargs):
        records.append(kwargs)

    monkeypatch.setattr(router, "record_request", fake_record_request)
    monkeypatch.setattr(router, "OPENROUTER_API_KEY", "or-key")
    monkeypatch.setattr(router, "QUALITY_GATE_ENABLED", False)

    req = ChatRequest(
        model="proxy/auto",
        messages=[{"role": "user", "content": "hello"}],
        stream=False,
    )
    response = await router.route_inference(req, {"x-api-key": "provider-key"})

    assert isinstance(response, dict)
    assert openrouter.calls
    assert openrouter.calls[0]["model"] == "proxy/cheap"
    assert records[0]["model_requested"] == "proxy/auto"
    assert records[0]["provider"] == "openrouter"
    assert records[0]["triage_complexity"] == "low"
    assert records[0]["triage_model_selected"] == "proxy/cheap"
    assert records[0]["triage_capped"] is False


@pytest.mark.asyncio
async def test_auto_triage_high_routes_direct_via_high_alias(monkeypatch):
    records = []
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**kwargs):
        records.append(kwargs)

    monkeypatch.setattr(router, "record_request", fake_record_request)
    monkeypatch.setattr(router, "OPENROUTER_API_KEY", "or-key")
    monkeypatch.setattr(router, "QUALITY_GATE_ENABLED", False)

    req = ChatRequest(
        model="proxy/auto",
        messages=[{"role": "user", "content": "please summarize"}],
        system="X" * 1200,
        tools=[
            {
                "name": "tool_a",
                "input_schema": {"type": "object", "properties": {"a": {"type": "string"}}},
            },
            {
                "name": "tool_b",
                "input_schema": {"type": "object", "properties": {"b": {"type": "string"}}},
            },
            {
                "name": "tool_c",
                "input_schema": {"type": "object", "properties": {"c": {"type": "string"}}},
            },
        ],
        stop_sequences=["END"],
        temperature=0.0,
        stream=False,
    )
    response = await router.route_inference(
        req,
        {
            "x-api-key": "provider-key",
            "x-profile": "lead",
        },
    )

    assert isinstance(response, dict)
    assert anthropic.calls
    assert anthropic.calls[0]["model"] == router.FALLBACK_MODEL
    assert not openrouter.calls
    assert records[0]["model_requested"] == "proxy/auto"
    assert records[0]["provider"] == "anthropic"
    assert records[0]["triage_complexity"] == "high"
    assert records[0]["triage_model_selected"] == "proxy/high"
    assert records[0]["triage_capped"] is False


@pytest.mark.asyncio
async def test_auto_triage_respects_staff_profile_ceiling(monkeypatch):
    records = []
    anthropic = DummyAnthropic()
    openrouter = DummyOpenRouter()
    router.init_providers(anthropic, openrouter)

    async def fake_record_request(**kwargs):
        records.append(kwargs)

    monkeypatch.setattr(router, "record_request", fake_record_request)
    monkeypatch.setattr(router, "OPENROUTER_API_KEY", "or-key")
    monkeypatch.setattr(router, "QUALITY_GATE_ENABLED", False)

    req = ChatRequest(
        model="proxy/auto",
        messages=[{"role": "user", "content": "please summarize"}],
        system="X" * 1200,
        tools=[
            {
                "name": "tool_a",
                "input_schema": {"type": "object", "properties": {"a": {"type": "string"}}},
            },
            {
                "name": "tool_b",
                "input_schema": {"type": "object", "properties": {"b": {"type": "string"}}},
            },
            {
                "name": "tool_c",
                "input_schema": {"type": "object", "properties": {"c": {"type": "string"}}},
            },
        ],
        stop_sequences=["END"],
        temperature=0.0,
        stream=False,
    )
    response = await router.route_inference(
        req,
        {
            "x-api-key": "provider-key",
            "x-profile": "staff",
        },
    )

    assert isinstance(response, dict)
    assert openrouter.calls
    assert openrouter.calls[0]["model"] == "proxy/haiku"
    assert records[0]["model_requested"] == "proxy/auto"
    assert records[0]["provider"] == "openrouter"
    assert records[0]["triage_model_selected"] == "proxy/haiku"
    assert records[0]["triage_capped"] is True
    assert records[0]["triage_capped_reason"] == "staff_profile_ceiling"
