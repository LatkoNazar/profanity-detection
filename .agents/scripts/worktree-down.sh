#!/usr/bin/env bash
set -euo pipefail


TICKET_ID="${1:-}"
DELETE_BRANCH="${2:-true}"

if [[ -z "$TICKET_ID" ]]; then
  echo "Usage: $0 <ticket-id> [delete-branch:true|false]" >&2
  exit 1
fi
[[ "$TICKET_ID" =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2

REPO_ROOT="$(git rev-parse --show-toplevel)"
WT_DIR="$REPO_ROOT/.worktrees/wt-$TICKET_ID"
BRANCH_NAME="feat/$TICKET_ID"

# 4. Remove Git worktree and release slot
echo "==> [2/4] Removing Git worktree '$WT_DIR'..."
if [[ -d "$WT_DIR" ]]; then
  git worktree remove "$WT_DIR"
fi
git worktree prune

SLOT_FILE="$REPO_ROOT/.worktrees/.slots"
if [[ -f "$SLOT_FILE" ]]; then
  grep -v ":${TICKET_ID}$" "$SLOT_FILE" > "${SLOT_FILE}.tmp" || true
  mv "${SLOT_FILE}.tmp" "$SLOT_FILE"
fi

echo "==> [3/4] Cleaning branch '$BRANCH_NAME' (delete=$DELETE_BRANCH)..."
if [[ "$DELETE_BRANCH" == "true" ]] && git show-ref --verify --quiet "refs/heads/$BRANCH_NAME"; then
  git branch -d "$BRANCH_NAME" >/dev/null 2>&1 || true
fi

if [[ -x "$REPO_ROOT/.agents/scripts/runtime-state.sh" ]]; then
  "$REPO_ROOT/.agents/scripts/runtime-state.sh" "$TICKET_ID" "done" 0 0 "Worktree torn down" || true
fi

echo "✅ Worktree '$TICKET_ID' completely removed."
