#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

if ! command -v gh >/dev/null 2>&1; then
  echo "GitHub CLI (gh) is required." >&2
  exit 1
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "gh is not authenticated. Run: gh auth login" >&2
  exit 1
fi

remote_url="$(git remote get-url origin 2>/dev/null || true)"
if [ -z "${remote_url}" ]; then
  echo "No 'origin' remote configured for this repository." >&2
  echo "Set one first, e.g.:" >&2
  echo "  git remote add origin https://github.com/<owner>/<repo>.git" >&2
  exit 1
fi

repo_full_name="$(gh repo view --json nameWithOwner -q '.nameWithOwner')"
if [ -z "${repo_full_name}" ]; then
  echo "Could not resolve repository name from current directory." >&2
  exit 1
fi

default_branch="$(gh repo view --json defaultBranchRef -q '.defaultBranchRef.name')"
branch="${1:-$default_branch}"

echo "Applying branch protection on ${repo_full_name}:${branch}"

if ! gh api \
  --method PUT \
  "repos/${repo_full_name}/branches/${branch}/protection" \
  --input - <<'JSON'
{
  "required_status_checks": {
    "strict": true,
    "contexts": ["test"]
  },
  "enforce_admins": true,
  "required_pull_request_reviews": {
    "dismiss_stale_reviews": true,
    "require_code_owner_reviews": false,
    "required_approving_review_count": 1
  },
  "restrictions": null,
  "required_linear_history": true,
  "allow_force_pushes": false,
  "allow_deletions": false,
  "required_conversation_resolution": true,
  "lock_branch": false,
  "allow_fork_syncing": false
}
JSON
then
  echo "Failed to apply branch protection via API." >&2
  echo "If you received HTTP 403 for plan limitations, use local guardrails:" >&2
  echo "  ./scripts/check.sh" >&2
  echo "And enable required status checks once repository plan/settings allow it." >&2
  exit 1
fi

echo "Branch protection configured for ${branch}."
