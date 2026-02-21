#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
    .venv/bin/pip install -e ".[dev]"
fi

source .venv/bin/activate
exec uvicorn src.main:app --host 127.0.0.1 --port 8000 --reload
