#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

hook_path=".git/hooks/pre-push"

cat > "${hook_path}" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail

repo_root="$(git rev-parse --show-toplevel)"
cd "${repo_root}"

if [ ! -d ".venv" ]; then
  echo "Missing .venv. Create it first: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2
  exit 1
fi

source .venv/bin/activate

echo "pre-push: running tests..."
pytest -q

echo "pre-push: running compile check..."
python -m compileall -q src tests
HOOK

chmod +x "${hook_path}"
echo "Installed pre-push hook at ${hook_path}"
