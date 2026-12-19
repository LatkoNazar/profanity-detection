#!/usr/bin/env bash
set -euo pipefail


TICKET_ID="${1:-}"
BASE_BRANCH="${2:-main}"

if [[ -z "$TICKET_ID" ]]; then
  echo "Usage: $0 <ticket-id> [base-branch]" >&2
  exit 1
fi
[[ "$TICKET_ID" =~ ^[a-zA-Z0-9_-]+$ ]] || exit 2

REPO_ROOT="$(git rev-parse --show-toplevel)"
WORKFLOW_JSON="$REPO_ROOT/.agents/workflow.json"

WT_DIR="$REPO_ROOT/.worktrees/wt-$TICKET_ID"
BRANCH_NAME="feat/$TICKET_ID"

mkdir -p "$REPO_ROOT/.worktrees"

# 1. Allocate a unique slot (1..20) for PORT_OFFSET and Redis DB isolation
SLOT_FILE="$REPO_ROOT/.worktrees/.slots"
touch "$SLOT_FILE"
WT_SLOT=1
while grep -q "^${WT_SLOT}:" "$SLOT_FILE" 2>/dev/null; do
  WT_SLOT=$((WT_SLOT + 1))
done
grep -v ":${TICKET_ID}$" "$SLOT_FILE" > "${SLOT_FILE}.tmp" || true
echo "${WT_SLOT}:${TICKET_ID}" >> "${SLOT_FILE}.tmp"
mv "${SLOT_FILE}.tmp" "$SLOT_FILE"

PORT_OFFSET=$((WT_SLOT * 100))

echo "==> [1/5] Creating Git worktree at $WT_DIR (branch: $BRANCH_NAME, slot: $WT_SLOT, port offset: +$PORT_OFFSET)"
if [[ ! -d "$WT_DIR" ]]; then
  if git show-ref --verify --quiet "refs/heads/$BRANCH_NAME"; then
    git worktree add "$WT_DIR" "$BRANCH_NAME"
  else
    git worktree add -b "$BRANCH_NAME" "$WT_DIR" "$BASE_BRANCH"
  fi
fi

if [[ -x "$REPO_ROOT/.agents/scripts/runtime-state.sh" ]]; then
  "$REPO_ROOT/.agents/scripts/runtime-state.sh" "$TICKET_ID" "worktree-up" 0 0 "Worktree & sandbox ready" || true
fi

TICKET_FILE="$REPO_ROOT/.agents/tickets/${TICKET_ID}.md"
if [[ -f "$TICKET_FILE" ]] && grep -qE '^status:[[:space:]]*ready-for-agent([[:space:]]|$)' "$TICKET_FILE"; then
  sed -i -E 's/^status:[[:space:]]*ready-for-agent([[:space:]]|$)/status: in-progress\1/' "$TICKET_FILE" || true
fi

echo "✅ Worktree + isolated Python checkout ready at: $WT_DIR"
