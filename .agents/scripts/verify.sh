#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
REPO_ROOT="$PWD"
MODE="${1:---affected}"
RUNTIME_STATE_SCRIPT="$REPO_ROOT/.agents/scripts/runtime-state.sh"

detect_active_ticket_id() {
  if [[ -n "${ACTIVE_TICKET_ID:-}" ]]; then
    printf '%s\n' "$ACTIVE_TICKET_ID"
    return 0
  fi

  local dir_name
  dir_name="$(basename "$REPO_ROOT")"
  if [[ "$dir_name" == wt-* ]]; then
    printf '%s\n' "${dir_name#wt-}"
    return 0
  fi

  local tickets_dir="$REPO_ROOT/.agents/tickets"
  if [[ -d "$tickets_dir" ]]; then
    local matches=()
    local ticket_file
    for ticket_file in "$tickets_dir"/*.md; do
      [[ -f "$ticket_file" ]] || continue
      if grep -qE '^status:[[:space:]]*in-progress([[:space:]]|$)' "$ticket_file" 2>/dev/null; then
        matches+=("$(basename "$ticket_file" .md)")
      fi
    done
    if [[ ${#matches[@]} -eq 1 ]]; then
      printf '%s\n' "${matches[0]}"
      return 0
    fi
  fi

  return 0
}

VERIFY_TICKET_ID="$(detect_active_ticket_id)"
if [[ -n "$VERIFY_TICKET_ID" && -x "$RUNTIME_STATE_SCRIPT" ]]; then
  "$RUNTIME_STATE_SCRIPT" "$VERIFY_TICKET_ID" "verifying" 0 0 "Running verify.sh ($MODE)" "" || true
  on_verify_exit() {
    local exit_code=$?
    if [[ $exit_code -eq 0 ]]; then
      "$RUNTIME_STATE_SCRIPT" "$VERIFY_TICKET_ID" "verified" 0 0 "verify.sh ($MODE) passed" "" || true
    else
      "$RUNTIME_STATE_SCRIPT" "$VERIFY_TICKET_ID" "verify-failed" 0 0 "verify.sh ($MODE) failed (exit $exit_code)" "" || true
    fi
  }
  trap on_verify_exit EXIT
fi

if [[ "$MODE" != --contracts-only ]]; then
  ./.agents/scripts/lint-comments.sh "$@"
fi
VERIFY_PYTHON=python3
if [[ -x .venv/bin/python3 ]]; then
  VERIFY_PYTHON=.venv/bin/python3
fi
"$VERIFY_PYTHON" -B .agents/scripts/check_python.py verify "$@"
