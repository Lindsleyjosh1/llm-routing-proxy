#!/usr/bin/env bash
# Online-safe SQLite backup for llm-routing-proxy metrics DB.
# Usage: ./scripts/backup-metrics.sh
# Env vars:
#   DB_PATH               - SQLite database path (default: proxy_metrics.db)
#   METRICS_BACKUP_DIR    - Backup destination (default: /var/backups/llm-routing-proxy)
#   METRICS_BACKUP_KEEP_DAYS - Delete backups older than N days (default: 14)
set -euo pipefail

cd "$(dirname "$0")/.."

DB_PATH="${DB_PATH:-proxy_metrics.db}"
BACKUP_DIR="${METRICS_BACKUP_DIR:-/var/backups/llm-routing-proxy}"
KEEP_DAYS="${METRICS_BACKUP_KEEP_DAYS:-14}"

if [ ! -f "$DB_PATH" ]; then
    echo "ERROR: Database not found at $DB_PATH" >&2
    exit 1
fi

mkdir -p "$BACKUP_DIR"

TIMESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="${BACKUP_DIR}/proxy_metrics_${TIMESTAMP}.db"

echo "Backing up $DB_PATH -> $BACKUP_FILE"
sqlite3 "$DB_PATH" ".backup '$BACKUP_FILE'"

if [ ! -s "$BACKUP_FILE" ]; then
    echo "ERROR: Backup file is empty or missing" >&2
    exit 1
fi

echo "Backup complete: $(du -h "$BACKUP_FILE" | cut -f1)"

# Clean up old backups
DELETED=$(find "$BACKUP_DIR" -name "proxy_metrics_*.db" -mtime +"$KEEP_DAYS" -print -delete | wc -l | tr -d ' ')
if [ "$DELETED" -gt 0 ]; then
    echo "Cleaned up $DELETED backup(s) older than $KEEP_DAYS days"
fi
