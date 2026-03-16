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

## VM Deploy (systemd)

1. Clone to `/opt/llm-routing-proxy` and create the venv:
```bash
cd /opt/llm-routing-proxy
python3 -m venv .venv
.venv/bin/pip install .
```

2. Install the systemd service:
```bash
sudo ./scripts/install-systemd-service.sh
```

3. Edit secrets:
```bash
sudo vim /etc/llm-routing-proxy/env
```

4. Start:
```bash
sudo systemctl start llm-routing-proxy
curl http://127.0.0.1:8000/health
```

5. Schedule maintenance cron jobs:
```cron
# Prune old metrics daily at 3 AM
0 3 * * * /opt/llm-routing-proxy/scripts/prune-metrics.sh
# Backup database daily at 2 AM
0 2 * * * /opt/llm-routing-proxy/scripts/backup-metrics.sh
```

## Docker Deploy

Build and run:
```bash
docker compose up -d
curl http://localhost:8000/health
```

Or build manually:
```bash
docker build -t llm-routing-proxy .
docker run -p 8000:8000 --env-file .env llm-routing-proxy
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
