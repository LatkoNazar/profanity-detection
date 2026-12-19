#!/usr/bin/env bash
set -euo pipefail

cat >/dev/null || true

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
if [[ ! -f "$REPO_ROOT/.agents/workflow.json" ]]; then
  exit 0
fi

REMINDER="[agents-workflow] Start every non-trivial turn via orchestrate-work (.agents/skills/orchestrate-work/SKILL.md). Ticket-First Gate: no source edits without an in-progress ticket. Use ./.agents/scripts/worktree-up.sh <id> (never raw git worktree add), brief workers with .agents/agents/<role>.md + .agents/rules/*.md, and log handoffs via ./.agents/scripts/runtime-state.sh."

if command -v jq >/dev/null 2>&1; then
  jq -cn --arg msg "$REMINDER" '{
    additionalContext: $msg,
    hookSpecificOutput: {
      hookEventName: "UserPromptSubmit",
      additionalContext: $msg
    }
  }'
elif command -v python3 >/dev/null 2>&1; then
  python3 -c '
import sys, json
msg = sys.argv[1]
print(json.dumps({
    "additionalContext": msg,
    "hookSpecificOutput": {
        "hookEventName": "UserPromptSubmit",
        "additionalContext": msg
    }
}))' "$REMINDER"
else
  printf '{"additionalContext":"%s","hookSpecificOutput":{"hookEventName":"UserPromptSubmit","additionalContext":"%s"}}\n' "$REMINDER" "$REMINDER"
fi
