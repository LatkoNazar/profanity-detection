#!/usr/bin/env bash
set -euo pipefail

INPUT_JSON="$(cat || true)"
if [[ -z "$INPUT_JSON" ]]; then
  exit 0
fi

extract_target_path() {
  if command -v jq >/dev/null 2>&1; then
    echo "$INPUT_JSON" | jq -r '.tool_input.file_path // .tool_input.path // .tool_input.Path // .tool_input.TargetFile // .file_path // .path // .Path // .TargetFile // empty' 2>/dev/null || true
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c '
import sys, json
try:
    d = json.loads(sys.stdin.read())
    ti = d.get("tool_input") or {}
    val = (
        ti.get("file_path")
        or ti.get("path")
        or ti.get("Path")
        or ti.get("TargetFile")
        or d.get("file_path")
        or d.get("path")
        or d.get("Path")
        or d.get("TargetFile")
        or ""
    )
    print(val)
except Exception:
    pass
' <<< "$INPUT_JSON" 2>/dev/null || true
  else
    echo "$INPUT_JSON" | grep -oE '"(file_path|path|Path|TargetFile)"\s*:\s*"[^"]+"' | head -n 1 | sed -E 's/.*:\s*"([^"]+)".*/\1/' || true
  fi
}

TARGET_PATH="$(extract_target_path)"
if [[ -z "$TARGET_PATH" ]]; then
  exit 0
fi

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
REPO_ROOT_REAL="$(cd "$REPO_ROOT" 2>/dev/null && pwd -P || echo "$REPO_ROOT")"
PWD_REAL="$(pwd -P)"

normalize_rel_path() {
  local raw="$1"
  local abs_path=""

  if [[ "$raw" == /* ]]; then
    abs_path="$raw"
  else
    abs_path="$PWD_REAL/$raw"
  fi

  if command -v python3 >/dev/null 2>&1; then
    abs_path="$(python3 -c 'import os, sys; print(os.path.normpath(sys.argv[1]))' "$abs_path" 2>/dev/null || echo "$abs_path")"
  fi

  if [[ "$abs_path" == "$REPO_ROOT_REAL"/* ]]; then
    printf '%s\n' "${abs_path#"$REPO_ROOT_REAL"/}"
    return 0
  fi

  if [[ "$abs_path" == "$REPO_ROOT"/* ]]; then
    printf '%s\n' "${abs_path#"$REPO_ROOT"/}"
    return 0
  fi

  return 1
}

REL_PATH=""
if ! REL_PATH="$(normalize_rel_path "$TARGET_PATH")"; then
  exit 0
fi

REL_PATH="${REL_PATH#./}"

case "$REL_PATH" in
  .agents/*|.claude/*|.codex/*|.gemini/*|.cursor/*|.devin/*|docs/*|AGENTS.md|CLAUDE.md|PROJECT.md|GLOSSARY.md|README.md|.gitignore|.mcp.json)
    exit 0
    ;;
esac

WORKFLOW_JSON="$REPO_ROOT/.agents/workflow.json"
if [[ ! -f "$WORKFLOW_JSON" ]]; then
  exit 0
fi

is_ticket_gate_enabled() {
  if command -v jq >/dev/null 2>&1; then
    jq -r 'if .requireActiveTicket == false then "false" else "true" end' "$WORKFLOW_JSON" 2>/dev/null || echo "true"
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c '
import sys, json
try:
    with open(sys.argv[1], "r", encoding="utf-8") as f:
        d = json.load(f)
    print("false" if d.get("requireActiveTicket") is False else "true")
except Exception:
    print("true")
' "$WORKFLOW_JSON" 2>/dev/null || echo "true"
  else
    if grep -qE '"requireActiveTicket"[[:space:]]*:[[:space:]]*false' "$WORKFLOW_JSON" 2>/dev/null; then
      echo "false"
    else
      echo "true"
    fi
  fi
}

if [[ "$(is_ticket_gate_enabled)" == "false" ]]; then
  exit 0
fi

resolve_main_repo_root() {
  local common_dir
  common_dir="$(git rev-parse --git-common-dir 2>/dev/null || true)"
  if [[ -z "$common_dir" ]]; then
    printf '%s\n' "$REPO_ROOT"
    return 0
  fi
  if [[ "$common_dir" != /* ]]; then
    common_dir="$(cd "$REPO_ROOT" && cd "$common_dir" 2>/dev/null && pwd -P || echo "$common_dir")"
  else
    common_dir="$(cd "$common_dir" 2>/dev/null && pwd -P || echo "$common_dir")"
  fi
  if [[ "$(basename "$common_dir")" == ".git" ]]; then
    dirname "$common_dir"
    return 0
  fi
  printf '%s\n' "$REPO_ROOT"
}

has_active_ticket_in_dir() {
  local dir="$1"
  [[ -d "$dir" ]] || return 1
  local ticket_file
  for ticket_file in "$dir"/*.md; do
    [[ -f "$ticket_file" ]] || continue
    if grep -qE '^status:[[:space:]]*in[-_]progress([[:space:]]|$)' "$ticket_file" 2>/dev/null; then
      return 0
    fi
  done
  return 1
}

if has_active_ticket_in_dir "$REPO_ROOT/.agents/tickets"; then
  exit 0
fi

MAIN_REPO_ROOT="$(resolve_main_repo_root)"
if [[ "$MAIN_REPO_ROOT" != "$REPO_ROOT" ]] && has_active_ticket_in_dir "$MAIN_REPO_ROOT/.agents/tickets"; then
  exit 0
fi

deny_edit() {
  local reason="$1"
  if command -v jq >/dev/null 2>&1; then
    jq -cn --arg reason "$reason" '{
      decision: "block",
      reason: $reason,
      hookSpecificOutput: {
        hookEventName: "PreToolUse",
        permissionDecision: "deny",
        permissionDecisionReason: $reason
      }
    }'
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c '
import sys, json
reason = sys.argv[1]
print(json.dumps({
    "decision": "block",
    "reason": reason,
    "hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": reason
    }
}))' "$reason"
  else
    echo "{\"decision\":\"block\",\"reason\":\"$reason\"}"
  fi
  exit 0
}

deny_edit "Blocked by Ticket-First Gate: No active 'status: in-progress' ticket found in .agents/tickets/. Create a ticket (or run /aw-to-tickets) and set 'status: in-progress' before editing source code."
