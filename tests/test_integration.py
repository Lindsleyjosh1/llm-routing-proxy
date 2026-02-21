"""Integration tests — requires running proxy or mocked providers."""

# These tests are for manual verification with real API keys.
# Run with: python -m pytest tests/test_integration.py -v -s
#
# For automated CI, mock the providers instead.

import pytest


@pytest.mark.skip(reason="Requires running proxy with real API keys")
class TestIntegration:
    """Placeholder for integration tests.

    To test manually:
    1. Start the proxy: uvicorn src.main:app --host 127.0.0.1 --port 8000
    2. Run: ANTHROPIC_BASE_URL=http://127.0.0.1:8000 claude
    3. Verify normal conversation, file reads, and tool use work
    4. Check /metrics endpoint: curl http://127.0.0.1:8000/metrics
    """

    async def test_health_endpoint(self):
        import httpx
        async with httpx.AsyncClient() as client:
            resp = await client.get("http://127.0.0.1:8000/health")
            assert resp.status_code == 200
            assert resp.json()["status"] == "ok"

    async def test_metrics_endpoint(self):
        import httpx
        async with httpx.AsyncClient() as client:
            resp = await client.get("http://127.0.0.1:8000/metrics")
            assert resp.status_code == 200
            assert "by_model" in resp.json()
