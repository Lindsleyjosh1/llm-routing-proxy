# llm-routing-proxy

Transparent Anthropic-compatible proxy with:
- cheap-model routing via OpenRouter
- quality-gate escalation to Anthropic fallback
- circuit breaker protection
- cost and latency metrics in SQLite

## Quick Start

1. Create and activate a virtual environment:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

2. Configure environment:
```bash
cp .env.example .env
```
Required env vars:
- `PROXY_AUTH_TOKEN`
- `ANTHROPIC_API_KEY`
- `OPENROUTER_API_KEY`

3. Start the service:
```bash
./scripts/run.sh
```

Service defaults:
- base URL: `http://127.0.0.1:8000`
- metrics DB: `proxy_metrics.db`

## Auth and Headers

Protected endpoints:
- `POST /v1/messages`
- `GET /metrics`

Required proxy auth header:
- `x-proxy-auth: <PROXY_AUTH_TOKEN>`

Optional request correlation header:
- `x-request-id: <your-correlation-id>`

Provider key override precedence for Anthropic-bound calls:
1. `x-anthropic-api-key`
2. `x-api-key`
3. `ANTHROPIC_API_KEY` (environment fallback)

## Endpoints

- `GET /health`  
  Liveness check (always open).
- `GET /health/ready`  
  Readiness check (200 only when providers and DB are initialized).
- `POST /v1/messages`  
  Anthropic-compatible messages route.
- `GET /metrics?hours=24`  
  Aggregated cost/usage summary for the time window.

## cURL Examples

Health:
```bash
curl -s http://127.0.0.1:8000/health
```

Ready:
```bash
curl -s http://127.0.0.1:8000/health/ready
```

Messages:
```bash
curl -s http://127.0.0.1:8000/v1/messages \
  -H "content-type: application/json" \
  -H "x-proxy-auth: $PROXY_AUTH_TOKEN" \
  -H "x-request-id: demo-req-1" \
  -d '{
    "model": "proxy/haiku",
    "messages": [{"role":"user","content":"Say hello"}]
  }'
```

Metrics:
```bash
curl -s "http://127.0.0.1:8000/metrics?hours=24" \
  -H "x-proxy-auth: $PROXY_AUTH_TOKEN"
```

## Local Validation

Run test suite:
```bash
pytest -q
```

Run compile check:
```bash
python -m compileall -q src tests
```

Run pre-deploy guardrails:
```bash
./scripts/check.sh
```

Apply GitHub branch protection (after adding `origin`):
```bash
./scripts/set-branch-protection.sh
```

Install local pre-push guardrails:
```bash
./scripts/install-pre-push-hook.sh
```

## Deploy Checklist

Before deploy:
1. Confirm env vars are set: `PROXY_AUTH_TOKEN`, `ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`.
2. Run `./scripts/check.sh`.
3. Verify protected endpoint behavior:
   - `GET /metrics` without `x-proxy-auth` returns `401`.
   - `GET /metrics` with valid `x-proxy-auth` returns `200`.

## Troubleshooting

- Startup fails with missing proxy token:
  - Ensure `PROXY_AUTH_TOKEN` is defined.
- Auth failures (`401`):
  - Verify `x-proxy-auth` exactly matches `PROXY_AUTH_TOKEN`.
- `h2` not installed warning:
  - Service automatically falls back to HTTP/1.1 for Anthropic client.
- Empty metrics:
  - Ensure requests were made within the requested time window.

## Additional Docs

- `docs/OPERATIONS.md`
- `docs/SECURITY.md`
- `docs/GITHUB_SETUP.md`
