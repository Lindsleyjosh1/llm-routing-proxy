"""Auth and startup behavior tests for FastAPI endpoints."""

from fastapi.testclient import TestClient
import pytest

import src.main as main_module


@pytest.fixture(autouse=True)
def patch_app_dependencies(monkeypatch):
    """Prevent network/DB side effects while testing auth gates."""

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def aclose(self):
            return None

    async def fake_route_inference(request_data, headers):
        return {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": request_data.model,
            "content": [{"type": "text", "text": "ok"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
        }

    async def fake_get_cost_summary(hours):
        return {
            "period_hours": hours,
            "total_requests": 0,
            "total_cost_usd": 0.0,
            "total_escalations": 0,
            "by_model": [],
        }

    async def fake_db_init():
        return None

    async def fake_db_close():
        return None

    monkeypatch.setattr(main_module, "route_inference", fake_route_inference)
    monkeypatch.setattr(main_module, "get_cost_summary", fake_get_cost_summary)
    monkeypatch.setattr(main_module.db, "init", fake_db_init)
    monkeypatch.setattr(main_module.db, "close", fake_db_close)
    monkeypatch.setattr(main_module, "init_providers", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main_module.httpx, "AsyncClient", FakeAsyncClient)


def test_health_is_open_without_auth_header(monkeypatch):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", "proxy-token")

    with TestClient(main_module.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_messages_requires_proxy_auth_header(monkeypatch):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", "proxy-token")
    payload = {"model": "proxy/haiku", "messages": [{"role": "user", "content": "hi"}]}

    with TestClient(main_module.app) as client:
        missing = client.post("/v1/messages", json=payload)
        wrong = client.post(
            "/v1/messages",
            json=payload,
            headers={"x-proxy-auth": "wrong-token"},
        )

    assert missing.status_code == 401
    assert wrong.status_code == 401


def test_metrics_allows_correct_proxy_auth(monkeypatch):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", "proxy-token")

    with TestClient(main_module.app) as client:
        response = client.get("/metrics", headers={"x-proxy-auth": "proxy-token"})

    assert response.status_code == 200
    assert response.json() == {
        "period_hours": 24,
        "total_requests": 0,
        "total_cost_usd": 0.0,
        "total_escalations": 0,
        "by_model": [],
    }


def test_startup_fails_closed_without_proxy_token(monkeypatch):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", None)

    with pytest.raises(RuntimeError, match="PROXY_AUTH_TOKEN is required"):
        with TestClient(main_module.app):
            pass


def test_health_ready_returns_503_when_dependencies_not_initialized(monkeypatch):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", "proxy-token")
    monkeypatch.setattr(main_module, "providers_ready", lambda: False)

    with TestClient(main_module.app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "not_ready"
    assert payload["reason"] == "providers_not_initialized"


def test_health_ready_returns_200_when_dependencies_initialized(monkeypatch):
    monkeypatch.setattr(main_module, "PROXY_AUTH_TOKEN", "proxy-token")
    monkeypatch.setattr(main_module, "providers_ready", lambda: True)

    async def fake_get_db():
        return object()

    monkeypatch.setattr(main_module.db, "get_db", fake_get_db)

    with TestClient(main_module.app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
