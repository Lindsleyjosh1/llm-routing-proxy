#!/usr/bin/env bash
# Prune old request rows from the metrics DB.
# Intended for cron: 0 3 * * * /opt/llm-routing-proxy/scripts/prune-metrics.sh
# Env vars:
#   METRICS_RETENTION_DAYS - Delete rows older than N days (default: 30)
set -euo pipefail

cd "$(dirname "$0")/.."

source .venv/bin/activate
exec python -m src.maintenance prune --days "${METRICS_RETENTION_DAYS:-30}"
