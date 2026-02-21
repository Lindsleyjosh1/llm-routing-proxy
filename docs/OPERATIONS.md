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
- `proxy_metrics.db` (default), configurable via `DB_PATH` env var

SQLite tuning (applied at startup):
- WAL journal mode for concurrent read/write
- `synchronous=NORMAL` for write performance
- `busy_timeout=5000` to avoid lock errors

Indexes created at startup:
- `idx_requests_timestamp` on `requests(timestamp)`
- `idx_requests_provider_model` on `requests(provider, model_used)`

## systemd Lifecycle

```bash
# Start / stop / restart
sudo systemctl start llm-routing-proxy
sudo systemctl stop llm-routing-proxy
sudo systemctl restart llm-routing-proxy

# Check status and recent logs
sudo systemctl status llm-routing-proxy
sudo journalctl -u llm-routing-proxy -f

# Disable auto-start on boot
sudo systemctl disable llm-routing-proxy
```

Configuration: `/etc/llm-routing-proxy/env`

## Backup and Restore

### Backup

Online-safe backup using SQLite `.backup` command:

```bash
./scripts/backup-metrics.sh
```

Environment variables:
- `METRICS_BACKUP_DIR` — destination directory (default: `/var/backups/llm-routing-proxy`)
- `METRICS_BACKUP_KEEP_DAYS` — auto-delete backups older than N days (default: `14`)

### Restore

```bash
sudo systemctl stop llm-routing-proxy
cp /var/backups/llm-routing-proxy/proxy_metrics_YYYYMMDD_HHMMSS.db /opt/llm-routing-proxy/proxy_metrics.db
sudo systemctl start llm-routing-proxy
```

## Retention Pruning

Delete old request rows to keep the database lean:

```bash
# Manual prune
python -m src.maintenance prune --days 30

# Via script (for cron)
./scripts/prune-metrics.sh
```

Recommended cron schedule:
```cron
0 3 * * * /opt/llm-routing-proxy/scripts/prune-metrics.sh
0 2 * * * /opt/llm-routing-proxy/scripts/backup-metrics.sh
```

Environment: `METRICS_RETENTION_DAYS` (default: `30`)

## Readiness Checks

Use `/health/ready` for load balancer or orchestrator probes:

```bash
curl -sf http://127.0.0.1:8000/health/ready
```

Returns `200` when providers and DB are initialized, `503` otherwise.

## Key Rotation Checklist

1. Generate new `PROXY_AUTH_TOKEN`.
2. Update deployment secrets store.
3. Roll service with new token.
4. Validate:
   - old token rejected (`401`)
   - new token accepted (`200` on `/metrics`)
5. Rotate provider keys (`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`) using the same controlled rollout.
