# Operations Guide

## Runtime Model

The service is designed as a long-running process:
- FastAPI app with lifespan startup/shutdown hooks
- shared HTTP clients for provider calls
- local SQLite metrics store (`proxy_metrics.db`)

## Startup Sequence

1. Validate `PROXY_AUTH_TOKEN` exists (fail-closed startup).
2. Initialize shared HTTP clients.
3. Initialize providers and router provider registry.
4. Initialize SQLite DB schema/indexes.
5. Begin serving requests.

## Shutdown Sequence

1. Close provider HTTP clients.
2. Close SQLite connection.

## Health Endpoints

- `GET /health`
  - Liveness indicator.
  - Should remain available for basic process checks.
- `GET /health/ready`
  - Readiness indicator.
  - Returns `503` if providers or DB are not initialized.

## Authentication Policy

Protected endpoints require:
- header: `x-proxy-auth`
- value: `PROXY_AUTH_TOKEN`

Do not reuse this header/value as provider credentials.

## Logs and Correlation

- Incoming `x-request-id` is accepted; one is generated if omitted.
- Request id is attached to log records.
- Response includes `x-request-id` header for traceability.

## Database and Performance

Metrics data lives in:
- `proxy_metrics.db`

Indexes created at startup:
- `idx_requests_timestamp` on `requests(timestamp)`
- `idx_requests_provider_model` on `requests(provider, model_used)`

## Key Rotation Checklist

1. Generate new `PROXY_AUTH_TOKEN`.
2. Update deployment secrets store.
3. Roll service with new token.
4. Validate:
   - old token rejected (`401`)
   - new token accepted (`200` on `/metrics`)
5. Rotate provider keys (`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) using the same controlled rollout.
