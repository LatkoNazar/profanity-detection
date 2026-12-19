#!/usr/bin/env bash
set -euo pipefail

INPUT_JSON="$(cat || true)"

if [[ -n "$INPUT_JSON" ]]; then
  STOP_ACTIVE="false"
  if command -v jq >/dev/null 2>&1; then
    STOP_ACTIVE="$(echo "$INPUT_JSON" | jq -r '.stop_hook_active // false' 2>/dev/null || echo "false")"
  elif command -v python3 >/dev/null 2>&1; then
    STOP_ACTIVE="$(python3 -c 'import sys, json; print(json.loads(sys.stdin.read()).get("stop_hook_active", False))' <<< "$INPUT_JSON" 2>/dev/null || echo "false")"
  fi
  if [[ "$STOP_ACTIVE" == "true" || "$STOP_ACTIVE" == "True" ]]; then
    exit 0
  fi
fi

CHANGED="$(git status --porcelain 2>/dev/null | grep -vE '(\.agents/specs/|\.agents/tickets/|GLOSSARY\.md|README\.md)' || true)"
if [[ -z "$CHANGED" ]]; then
  exit 0
fi

find_newest_node_bin() {
  local base_dir="$1"
  local d=""
  local candidate=""
  [[ -d "$base_dir" ]] || return 1
  candidate="$(
    for d in "$base_dir"/*/bin; do
      if [[ -x "$d/node" ]]; then
        printf '%s\n' "$d"
      fi
    done | (sort -V 2>/dev/null || sort) | tail -n 1
  )"
  if [[ -n "$candidate" ]]; then
    printf '%s\n' "$candidate"
    return 0
  fi
  return 1
}

ensure_node_in_path() {
  if command -v node >/dev/null 2>&1; then
    return 0
  fi

  local dir=""
  local nvm_bin=""
  local zed_bin=""
  nvm_bin="$(find_newest_node_bin "$HOME/.nvm/versions/node" || true)"
  zed_bin="$(find_newest_node_bin "$HOME/.local/share/zed/node" || true)"

  for dir in \
    "$HOME/.volta/bin" \
    "$HOME/.fnm/current/bin" \
    "$nvm_bin" \
    "$zed_bin" \
    "/opt/homebrew/bin" \
    "/usr/local/bin"; do
    if [[ -n "$dir" && -x "$dir/node" ]]; then
      export PATH="$dir:$PATH"
      return 0
    fi
  done
}

if [[ -x "./.agents/scripts/verify.sh" ]]; then
  ensure_node_in_path
  VERIFY_OUT="$(mktemp)"
  if ! ./.agents/scripts/verify.sh --affected >"$VERIFY_OUT" 2>&1; then
    ERR_TAIL="$(tail -n 40 "$VERIFY_OUT")"
    rm -f "$VERIFY_OUT"
    local_reason="Stop gate failed: ./.agents/scripts/verify.sh --affected reported errors. Fix them before finishing:\n$ERR_TAIL"
    if command -v jq >/dev/null 2>&1; then
      jq -cn --arg reason "$local_reason" '{
        decision: "block",
        reason: $reason
      }'
      exit 0
    elif command -v python3 >/dev/null 2>&1; then
      python3 -c 'import sys, json; print(json.dumps({"decision": "block", "reason": sys.argv[1]}))' "$local_reason"
      exit 0
    else
      echo "Stop gate failed: verify.sh --affected failed: $ERR_TAIL" >&2
      exit 2
    fi
  fi
  rm -f "$VERIFY_OUT"
fi

exit 0
