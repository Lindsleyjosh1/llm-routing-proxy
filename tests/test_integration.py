"""Deterministic mocked end-to-end tests via FastAPI TestClient."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
import pytest

import src.main as main_module
import src.router as router_module
from src import db as db_module


def _make_anthropic_stream(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    stop_reason: str = "end_turn",
) -> StreamingResponse:
    async def gen():
        yield (
            "event: message_start\n"
            f'data: {json.dumps({"type": "message_start", "message": {"id": "msg_stream", "type": "message", "role": "assistant", "model": model, "usage": {"input_tokens": input_tokens, "output_tokens": 0}, "content": [], "stop_reason": None, "stop_sequence": None}})}\n\n'
        ).encode("utf-8")
        yield (
            "event: message_delta\n"
            f'data: {json.dumps({"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None}, "usage": {"output_tokens": output_tokens}})}\n\n'
        ).encode("utf-8")
        yield b'event: message_stop\ndata: {"type":"message_stop"}\n\n'

    return StreamingResponse(gen(), media_type="text/event-stream")


class FakeAnthropicProvider:
    def __init__(self, _client):
        pass

    async def call(self, request_data, *, stream=False, api_key=None):
        logging.getLogger("proxy.anthropic").info(
            "FakeAnthropicProvider call model=%s stream=%s", request_data.model, stream
        )
        if stream:
            return _make_anthropic_stream(
                model=request_data.model,
                input_tokens=12,
                output_tokens=7,
            )
        return {
            "id": "msg_direct",
            "type": "message",
            "role": "assistant",
            "model": request_data.model,
            "content": [{"type": "text", "text": "direct"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }


class FakeOpenRouterProvider:
    def __init__(self, _client):
        pass

    async def call(self, request_data, *, stream=False, api_key=None):
        logging.getLogger("proxy.openrouter").info(
            "FakeOpenRouterProvider call model=%s stream=%s", request_data.model, stream
        )
        if stream:
            return _make_anthropic_stream(
                model=request_data.model,
                input_tokens=9,
                output_tokens=4,
            )
        return {
            "id": "msg_cheap",
            "type": "message",
            "role": "assistant",
            "model": request_data.model,
            "content": [{"type": "text", "text": "cheap"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 8, "output_tokens": 3},
        }


@pytest.fixture
def client(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", "proxy-token")
    monkeypatch.setattr(main_module, "AnthropicProvider", FakeAnthropicProvider)
    monkeypatch.setattr(main_module, "OpenRouterProvider", FakeOpenRouterProvider)
    monkeypatch.setattr(router_module, "OPENROUTER_API_KEY", "openrouter-server-key")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "integration_metrics.db")
    router_module._circuit_breaker.reset()

    with TestClient(main_module.app) as test_client:
        yield test_client


def _auth_headers(**extra):
    headers = {"x-proxy-auth": "proxy-token"}
    headers.update(extra)
    return headers


def test_health_and_ready_endpoints(client):
    health = client.get("/health")
    ready = client.get("/health/ready")

    assert health.status_code == 200
    assert ready.status_code == 200
    assert ready.json()["status"] == "ready"


def test_direct_anthropic_route_with_request_id_logging(client, caplog):
    payload = {
        "model": "claude-sonnet-4-20250514",
        "messages": [{"role": "user", "content": "hello"}],
    }

    with caplog.at_level(logging.INFO):
        response = client.post(
            "/v1/messages",
            headers=_auth_headers(
                **{"x-request-id": "rid-direct", "x-api-key": "provider-direct-key"}
            ),
            json=payload,
        )

    assert response.status_code == 200
    body = response.json()
    assert body["model"] == "claude-sonnet-4-20250514"

    correlated = [r for r in caplog.records if getattr(r, "request_id", None) == "rid-direct"]
    correlated_names = {r.name for r in correlated}
    assert "proxy.main" in correlated_names
    assert "proxy.router" in correlated_names
    assert "proxy.anthropic" in correlated_names


def test_cheap_openrouter_pass_through_records_metrics(client, monkeypatch):
    monkeypatch.setattr(router_module, "QUALITY_GATE_ENABLED", False)

    payload = {
        "model": "proxy/haiku",
        "messages": [{"role": "user", "content": "hello"}],
    }
    response = client.post("/v1/messages", headers=_auth_headers(), json=payload)
    assert response.status_code == 200

    metrics = client.get("/metrics", headers=_auth_headers()).json()
    assert metrics["total_requests"] >= 1
    assert any(row["provider"] == "openrouter" for row in metrics["by_model"])


def test_streaming_fallback_escalation_records_anthropic_telemetry(client, monkeypatch):
    monkeypatch.setattr(router_module, "QUALITY_GATE_ENABLED", True)

    async def fake_escalating_quality_gate(
        request_data,
        cheap_provider,
        fallback_provider,
        *,
        threshold=0.5,
    ):
        response = await fallback_provider.call(request_data, stream=True)
        return (
            response,
            {
                "escalated": True,
                "cheap_model": "anthropic/claude-3-haiku",
                "cheap_usage": {"input_tokens": 4, "output_tokens": 2},
                "cheap_latency_ms": 9,
                "quality_score": 0.2,
                "quality_issues": ["hallucinated_xml_tags"],
            },
        )

    monkeypatch.setattr(router_module, "process_with_quality_gate", fake_escalating_quality_gate)

    payload = {
        "model": "proxy/haiku",
        "messages": [{"role": "user", "content": "hello"}],
        "stream": True,
    }
    with client.stream(
        "POST",
        "/v1/messages",
        headers=_auth_headers(),
        json=payload,
    ) as response:
        body = b"".join(response.iter_bytes())
        assert response.status_code == 200

    assert b"message_start" in body
    assert b"message_delta" in body

    metrics = client.get("/metrics", headers=_auth_headers()).json()
    assert metrics["total_escalations"] >= 1
    assert any(row["provider"] == "openrouter" and row["escalations"] >= 1 for row in metrics["by_model"])
    assert any(row["provider"] == "anthropic" for row in metrics["by_model"])
