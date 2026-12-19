#!/usr/bin/env bash
set -euo pipefail

TICKET_ID="${1:-}"
PHASE="${2:-}"
ATTEMPT="${3:-0}"
CONTEXT_TOKENS="${4:-0}"
LAST_MESSAGE="${5:-}"
LOG_TAIL="${6:-}"

if [[ -z "$TICKET_ID" || -z "$PHASE" ]]; then
  echo "Usage: $0 <ticket-id> <phase> [attempt] [context_tokens] [last_message] [log_tail]" >&2
  exit 1
fi

if [[ ! "$ATTEMPT" =~ ^[0-9]+$ ]]; then
  ATTEMPT=0
fi

if [[ ! "$CONTEXT_TOKENS" =~ ^[0-9]+$ ]]; then
  CONTEXT_TOKENS=0
fi

ENV_SMART_ZONE_LIMIT="${SMART_ZONE_LIMIT:-}"
FROM_AGENT="${FROM_AGENT:-}"
TO_AGENT="${TO_AGENT:-}"
DURATION_SEC="${DURATION_SEC:-0}"
VERDICT="${VERDICT:-}"

if [[ -z "$FROM_AGENT" ]]; then
  if [[ "$PHASE" == "worktree-up" ]]; then
    FROM_AGENT="orchestrator"
  else
    FROM_AGENT="$PHASE"
  fi
fi

if [[ ! "$DURATION_SEC" =~ ^[0-9]+$ ]]; then
  DURATION_SEC=0
fi

resolve_main_repo_root() {
  local repo_root common_dir
  repo_root="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
  common_dir="$(git rev-parse --git-common-dir 2>/dev/null || true)"
  if [[ -z "$common_dir" ]]; then
    printf '%s\n' "$repo_root"
    return 0
  fi
  if [[ "$common_dir" != /* ]]; then
    common_dir="$(cd "$repo_root" && cd "$common_dir" 2>/dev/null && pwd -P || echo "$common_dir")"
  else
    common_dir="$(cd "$common_dir" 2>/dev/null && pwd -P || echo "$common_dir")"
  fi
  if [[ "$(basename "$common_dir")" == ".git" ]]; then
    dirname "$common_dir"
    return 0
  fi
  printf '%s\n' "$repo_root"
}

MAIN_REPO_ROOT="$(resolve_main_repo_root)"
WORKFLOW_JSON="$MAIN_REPO_ROOT/.agents/workflow.json"
RUNTIME_DIR="$MAIN_REPO_ROOT/.agents/runtime"

MAX_ATTEMPTS=3
SMART_ZONE_LIMIT=100000
if [[ -f "$WORKFLOW_JSON" ]] && command -v jq >/dev/null 2>&1; then
  MAX_ATTEMPTS="$(jq -r '.orchestration.maxReviewIterations // 3' "$WORKFLOW_JSON" 2>/dev/null || echo 3)"
  SMART_ZONE_LIMIT="$(jq -r '.orchestration.smartZoneLimitTokens // 100000' "$WORKFLOW_JSON" 2>/dev/null || echo 100000)"
fi

if [[ -n "$ENV_SMART_ZONE_LIMIT" ]]; then
  SMART_ZONE_LIMIT="$ENV_SMART_ZONE_LIMIT"
fi

if [[ ! "$MAX_ATTEMPTS" =~ ^[0-9]+$ ]]; then
  MAX_ATTEMPTS=3
fi

if [[ ! "$SMART_ZONE_LIMIT" =~ ^[0-9]+$ || "$SMART_ZONE_LIMIT" -le 0 ]]; then
  SMART_ZONE_LIMIT=100000
fi

if [[ "$CONTEXT_TOKENS" -gt "$SMART_ZONE_LIMIT" ]]; then
  SMART_ZONE_STATUS="overflow"
elif [[ $((CONTEXT_TOKENS * 100)) -ge $((SMART_ZONE_LIMIT * 75)) && "$CONTEXT_TOKENS" -gt 0 ]]; then
  SMART_ZONE_STATUS="warn"
elif [[ "$CONTEXT_TOKENS" -gt 0 ]]; then
  SMART_ZONE_STATUS="ok"
else
  SMART_ZONE_STATUS="unknown"
fi

UPDATED_AT="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"

mkdir -p "$RUNTIME_DIR"
TARGET_FILE="$RUNTIME_DIR/${TICKET_ID}.json"
TMP_FILE="$RUNTIME_DIR/.${TICKET_ID}.json.tmp.$$"
EVENTS_FILE="$RUNTIME_DIR/${TICKET_ID}.events.jsonl"

escape_json_str() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\r'/}"
  s="${s//$'\n'/\\n}"
  printf '%s' "$s"
}

if command -v jq >/dev/null 2>&1; then
  jq -n \
    --arg ticket_id "$TICKET_ID" \
    --arg phase "$PHASE" \
    --arg from_agent "$FROM_AGENT" \
    --arg to_agent "$TO_AGENT" \
    --argjson attempt "$ATTEMPT" \
    --argjson max_attempts "$MAX_ATTEMPTS" \
    --argjson duration_sec "$DURATION_SEC" \
    --argjson context_tokens "$CONTEXT_TOKENS" \
    --argjson smart_zone_limit "$SMART_ZONE_LIMIT" \
    --arg smart_zone_status "$SMART_ZONE_STATUS" \
    --arg verdict "$VERDICT" \
    --arg updated_at "$UPDATED_AT" \
    --arg last_message "$LAST_MESSAGE" \
    --arg log_tail "$LOG_TAIL" \
    '{
      ticket_id: $ticket_id,
      phase: $phase,
      from_agent: $from_agent,
      to_agent: $to_agent,
      attempt: $attempt,
      max_attempts: $max_attempts,
      duration_sec: $duration_sec,
      context_tokens: $context_tokens,
      smart_zone_limit: $smart_zone_limit,
      smart_zone_status: $smart_zone_status,
      verdict: $verdict,
      updated_at: $updated_at,
      last_message: $last_message,
      log_tail: $log_tail
    }' > "$TMP_FILE" && mv "$TMP_FILE" "$TARGET_FILE"
  jq -c -n \
    --arg ts "$UPDATED_AT" \
    --arg ticket_id "$TICKET_ID" \
    --arg phase "$PHASE" \
    --arg from_agent "$FROM_AGENT" \
    --arg to_agent "$TO_AGENT" \
    --argjson attempt "$ATTEMPT" \
    --argjson max_attempts "$MAX_ATTEMPTS" \
    --argjson duration_sec "$DURATION_SEC" \
    --argjson context_tokens "$CONTEXT_TOKENS" \
    --argjson smart_zone_limit "$SMART_ZONE_LIMIT" \
    --arg smart_zone_status "$SMART_ZONE_STATUS" \
    --arg verdict "$VERDICT" \
    --arg message "$LAST_MESSAGE" \
    --arg log_tail "$LOG_TAIL" \
    '{
      ts: $ts,
      ticket_id: $ticket_id,
      phase: $phase,
      from_agent: $from_agent,
      to_agent: $to_agent,
      attempt: $attempt,
      max_attempts: $max_attempts,
      duration_sec: $duration_sec,
      context_tokens: $context_tokens,
      smart_zone_limit: $smart_zone_limit,
      smart_zone_status: $smart_zone_status,
      verdict: $verdict,
      message: $message,
      log_tail: $log_tail
    }' >> "$EVENTS_FILE"
else
  ESC_FROM="$(escape_json_str "$FROM_AGENT")"
  ESC_TO="$(escape_json_str "$TO_AGENT")"
  ESC_VERDICT="$(escape_json_str "$VERDICT")"
  ESC_MSG="$(escape_json_str "$LAST_MESSAGE")"
  ESC_TAIL="$(escape_json_str "$LOG_TAIL")"
  printf '{"ticket_id":"%s","phase":"%s","from_agent":"%s","to_agent":"%s","attempt":%s,"max_attempts":%s,"duration_sec":%s,"context_tokens":%s,"smart_zone_limit":%s,"smart_zone_status":"%s","verdict":"%s","updated_at":"%s","last_message":"%s","log_tail":"%s"}\n' \
    "$TICKET_ID" "$PHASE" "$ESC_FROM" "$ESC_TO" "$ATTEMPT" "$MAX_ATTEMPTS" "$DURATION_SEC" "$CONTEXT_TOKENS" "$SMART_ZONE_LIMIT" "$SMART_ZONE_STATUS" "$ESC_VERDICT" "$UPDATED_AT" "$ESC_MSG" "$ESC_TAIL" > "$TMP_FILE" && mv "$TMP_FILE" "$TARGET_FILE"
  printf '{"ts":"%s","ticket_id":"%s","phase":"%s","from_agent":"%s","to_agent":"%s","attempt":%s,"max_attempts":%s,"duration_sec":%s,"context_tokens":%s,"smart_zone_limit":%s,"smart_zone_status":"%s","verdict":"%s","message":"%s","log_tail":"%s"}\n' \
    "$UPDATED_AT" "$TICKET_ID" "$PHASE" "$ESC_FROM" "$ESC_TO" "$ATTEMPT" "$MAX_ATTEMPTS" "$DURATION_SEC" "$CONTEXT_TOKENS" "$SMART_ZONE_LIMIT" "$SMART_ZONE_STATUS" "$ESC_VERDICT" "$ESC_MSG" "$ESC_TAIL" >> "$EVENTS_FILE"
fi
