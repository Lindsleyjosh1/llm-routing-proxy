#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

required_vars=(
  "PROXY_AUTH_TOKEN"
  "ANTHROPIC_API_KEY"
  "OPENROUTER_API_KEY"
)

echo "Checking required environment variables..."
for var_name in "${required_vars[@]}"; do
  if [ -z "${!var_name:-}" ]; then
    echo "Missing required env var: ${var_name}" >&2
    exit 1
  fi
done

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
fi

source .venv/bin/activate
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e ".[dev]"

echo "Running tests..."
pytest -q

echo "Running compile check..."
python -m compileall -q src tests

PORT="${CHECK_PORT:-8010}"

echo "Starting local smoke instance on port ${PORT}..."
uvicorn src.main:app --host 127.0.0.1 --port "${PORT}" >/tmp/llm-routing-proxy-check.log 2>&1 &
SERVER_PID=$!

cleanup() {
  if kill -0 "${SERVER_PID}" >/dev/null 2>&1; then
    kill "${SERVER_PID}" >/dev/null 2>&1 || true
    wait "${SERVER_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

for _ in $(seq 1 30); do
  if ! kill -0 "${SERVER_PID}" >/dev/null 2>&1; then
    echo "Smoke server exited unexpectedly." >&2
    cat /tmp/llm-routing-proxy-check.log >&2 || true
    exit 1
  fi
  if curl -s "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1; then
    break
  fi
  sleep 0.25
done

health_code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/health")
if [ "${health_code}" != "200" ]; then
  echo "Health check failed: expected 200, got ${health_code}" >&2
  exit 1
fi

unauth_metrics_code=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${PORT}/metrics")
if [ "${unauth_metrics_code}" != "401" ]; then
  echo "Protected metrics check failed: expected 401 without auth, got ${unauth_metrics_code}" >&2
  exit 1
fi

auth_metrics_code=$(curl -s -o /dev/null -w "%{http_code}" \
  -H "x-proxy-auth: ${PROXY_AUTH_TOKEN}" \
  "http://127.0.0.1:${PORT}/metrics")
if [ "${auth_metrics_code}" != "200" ]; then
  echo "Protected metrics check failed: expected 200 with auth, got ${auth_metrics_code}" >&2
  exit 1
fi

echo "All checks passed."
