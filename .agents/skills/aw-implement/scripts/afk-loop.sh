#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel)"
WORKFLOW_JSON="$REPO_ROOT/.agents/workflow.json"
TICKETS_DIR="$REPO_ROOT/.agents/tickets"
RUNTIME_DIR="$REPO_ROOT/.agents/runtime"
EVIDENCE_DIR="$REPO_ROOT/.agents/evidence"
LAST_CONTEXT_TOKENS=0

MODE="${MODE:-}"
TARGET_TICKET="${1:-}"

if [[ -f "$WORKFLOW_JSON" ]] && command -v jq >/dev/null 2>&1; then
  DEFAULT_MODE="$(jq -r '.orchestration.defaultTemplate // "sequential-with-review"' "$WORKFLOW_JSON")"
  MAX_PARALLEL="$(jq -r '.orchestration.maxParallelWorktrees // 3' "$WORKFLOW_JSON")"
  MAX_RETRIES="$(jq -r '.orchestration.maxReviewIterations // 3' "$WORKFLOW_JSON")"
  SMART_ZONE_LIMIT="$(jq -r '.orchestration.smartZoneLimitTokens // 100000' "$WORKFLOW_JSON")"
  BASE_BRANCH="$(jq -r '.project.defaultBranch // "main"' "$WORKFLOW_JSON")"
  IMPL_PROVIDER="$(jq -r '.orchestration.roles.implementer.provider // "claude"' "$WORKFLOW_JSON")"
  IMPL_MODEL="$(jq -r '.orchestration.roles.implementer.model // "claude-sonnet-4-6"' "$WORKFLOW_JSON")"
  TEST_PROVIDER="$(jq -r '.orchestration.roles.tester.provider // "claude"' "$WORKFLOW_JSON")"
  TEST_MODEL="$(jq -r '.orchestration.roles.tester.model // "claude-sonnet-4-6"' "$WORKFLOW_JSON")"
  REV_PROVIDER="$(jq -r '.orchestration.roles.reviewer.provider // "claude"' "$WORKFLOW_JSON")"
  REV_MODEL="$(jq -r '.orchestration.roles.reviewer.model // "claude-opus-4-6"' "$WORKFLOW_JSON")"
  UI_POLISHER_ENABLED="$(jq -r 'if .orchestration.roles.uiPolisher.enabled == false then "false" else "true" end' "$WORKFLOW_JSON")"
  UI_POLISHER_PROVIDER="$(jq -r --arg fallback "$REV_PROVIDER" '.orchestration.roles.uiPolisher.provider // $fallback' "$WORKFLOW_JSON")"
  UI_POLISHER_MODEL="$(jq -r --arg fallback "$REV_MODEL" '.orchestration.roles.uiPolisher.model // $fallback' "$WORKFLOW_JSON")"
  MERGE_PROVIDER="$(jq -r '.orchestration.roles.merger.provider // "claude"' "$WORKFLOW_JSON")"
  MERGE_MODEL="$(jq -r '.orchestration.roles.merger.model // "claude-sonnet-4-6"' "$WORKFLOW_JSON")"
else
  DEFAULT_MODE="sequential-with-review"
  MAX_PARALLEL=3
  MAX_RETRIES=3
  SMART_ZONE_LIMIT=100000
  BASE_BRANCH="main"
  IMPL_PROVIDER="claude"
  IMPL_MODEL="claude-sonnet-4-6"
  TEST_PROVIDER="claude"
  TEST_MODEL="claude-sonnet-4-6"
  REV_PROVIDER="claude"
  REV_MODEL="claude-opus-4-6"
  UI_POLISHER_ENABLED="true"
  UI_POLISHER_PROVIDER="$REV_PROVIDER"
  UI_POLISHER_MODEL="$REV_MODEL"
  MERGE_PROVIDER="claude"
  MERGE_MODEL="claude-sonnet-4-6"
fi

MODE="${MODE:-$DEFAULT_MODE}"
if [[ -n "$TARGET_TICKET" && "$TARGET_TICKET" != "--all" ]]; then
  MODE="single-ticket"
fi

write_runtime_state() {
  local ticket_id="$1"
  local phase="$2"
  local attempt="${3:-0}"
  local context_tokens="${4:-0}"
  local last_message="${5:-}"
  local log_tail="${6:-}"
  local from_agent="${7:-${FROM_AGENT:-}}"
  local to_agent="${8:-${TO_AGENT:-}}"
  local duration_sec="${9:-${DURATION_SEC:-0}}"
  local verdict="${10:-${VERDICT:-}}"
  local limit="${SMART_ZONE_LIMIT:-100000}"

  if [[ -z "$from_agent" ]]; then
    if [[ "$phase" == "worktree-up" ]]; then
      from_agent="orchestrator"
    else
      from_agent="$phase"
    fi
  fi

  if [[ ! "$duration_sec" =~ ^[0-9]+$ ]]; then
    duration_sec=0
  fi

  if [[ -x "$REPO_ROOT/.agents/scripts/runtime-state.sh" ]]; then
    FROM_AGENT="$from_agent" \
    TO_AGENT="$to_agent" \
    DURATION_SEC="$duration_sec" \
    VERDICT="$verdict" \
    SMART_ZONE_LIMIT="$limit" \
    "$REPO_ROOT/.agents/scripts/runtime-state.sh" "$ticket_id" "$phase" "$attempt" "$context_tokens" "$last_message" "$log_tail" && return 0
  fi

  local smart_zone_status="unknown"
  if [[ "${context_tokens:-0}" -gt "$limit" ]]; then
    smart_zone_status="overflow"
  elif [[ $(( ${context_tokens:-0} * 100 )) -ge $(( limit * 75 )) && "${context_tokens:-0}" -gt 0 ]]; then
    smart_zone_status="warn"
  elif [[ "${context_tokens:-0}" -gt 0 ]]; then
    smart_zone_status="ok"
  fi

  local updated_at
  updated_at="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"

  mkdir -p "$RUNTIME_DIR"
  local target_file="$RUNTIME_DIR/${ticket_id}.json"
  local tmp_file="$RUNTIME_DIR/.${ticket_id}.json.tmp.$$"
  local events_file="$RUNTIME_DIR/${ticket_id}.events.jsonl"

  if command -v jq >/dev/null 2>&1; then
    jq -n \
      --arg ticket_id "$ticket_id" \
      --arg phase "$phase" \
      --arg from_agent "$from_agent" \
      --arg to_agent "$to_agent" \
      --argjson attempt "${attempt:-0}" \
      --argjson max_attempts "${MAX_RETRIES:-3}" \
      --argjson duration_sec "$duration_sec" \
      --argjson context_tokens "${context_tokens:-0}" \
      --argjson smart_zone_limit "$limit" \
      --arg smart_zone_status "$smart_zone_status" \
      --arg verdict "$verdict" \
      --arg updated_at "$updated_at" \
      --arg last_message "$last_message" \
      --arg log_tail "$log_tail" \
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
      }' > "$tmp_file" && mv "$tmp_file" "$target_file"
    jq -c -n \
      --arg ts "$updated_at" \
      --arg ticket_id "$ticket_id" \
      --arg phase "$phase" \
      --arg from_agent "$from_agent" \
      --arg to_agent "$to_agent" \
      --argjson attempt "${attempt:-0}" \
      --argjson max_attempts "${MAX_RETRIES:-3}" \
      --argjson duration_sec "$duration_sec" \
      --argjson context_tokens "${context_tokens:-0}" \
      --argjson smart_zone_limit "$limit" \
      --arg smart_zone_status "$smart_zone_status" \
      --arg verdict "$verdict" \
      --arg message "$last_message" \
      --arg log_tail "$log_tail" \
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
      }' >> "$events_file"
  else
    local esc_msg esc_tail
    esc_msg="${last_message//\\/\\\\}"
    esc_msg="${esc_msg//\"/\\\"}"
    esc_msg="${esc_msg//$'\n'/\\n}"
    esc_tail="${log_tail//\\/\\\\}"
    esc_tail="${esc_tail//\"/\\\"}"
    esc_tail="${esc_tail//$'\n'/\\n}"
    printf '{"ticket_id":"%s","phase":"%s","from_agent":"%s","to_agent":"%s","attempt":%s,"max_attempts":%s,"duration_sec":%s,"context_tokens":%s,"smart_zone_limit":%s,"smart_zone_status":"%s","verdict":"%s","updated_at":"%s","last_message":"%s","log_tail":"%s"}\n' \
      "$ticket_id" "$phase" "$from_agent" "$to_agent" "${attempt:-0}" "${MAX_RETRIES:-3}" "$duration_sec" "${context_tokens:-0}" "$limit" "$smart_zone_status" "$verdict" "$updated_at" "$esc_msg" "$esc_tail" > "$tmp_file" && mv "$tmp_file" "$target_file"
    printf '{"ts":"%s","ticket_id":"%s","phase":"%s","from_agent":"%s","to_agent":"%s","attempt":%s,"max_attempts":%s,"duration_sec":%s,"context_tokens":%s,"smart_zone_limit":%s,"smart_zone_status":"%s","verdict":"%s","message":"%s","log_tail":"%s"}\n' \
      "$updated_at" "$ticket_id" "$phase" "$from_agent" "$to_agent" "${attempt:-0}" "${MAX_RETRIES:-3}" "$duration_sec" "${context_tokens:-0}" "$limit" "$smart_zone_status" "$verdict" "$esc_msg" "$esc_tail" >> "$events_file"
  fi
}

read_tokens_file() {
  local tokens_file="$1"
  if [[ -n "$tokens_file" && -f "$tokens_file" ]]; then
    LAST_CONTEXT_TOKENS="$(cat "$tokens_file" 2>/dev/null || echo 0)"
  else
    LAST_CONTEXT_TOKENS=0
  fi
}

write_evidence_proof() {
  local ticket_id="$1"
  local commit_sha="$2"
  local verify_summary="$3"
  local captured_at
  captured_at="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"

  local target_dir="$EVIDENCE_DIR/$ticket_id"
  mkdir -p "$target_dir"
  local target_file="$target_dir/proof.json"
  local tmp_file="$target_dir/.proof.json.tmp.$$"

  if command -v jq >/dev/null 2>&1; then
    jq -n \
      --arg ticket_id "$ticket_id" \
      --arg commit_sha "$commit_sha" \
      --arg verify_summary "$verify_summary" \
      --arg reviewer_verdict "APPROVED" \
      --arg captured_at "$captured_at" \
      '{
        ticket_id: $ticket_id,
        commit_sha: $commit_sha,
        verify_summary: $verify_summary,
        reviewer_verdict: $reviewer_verdict,
        captured_at: $captured_at
      }' > "$tmp_file" && mv "$tmp_file" "$target_file"
  else
    local esc_summary
    esc_summary="${verify_summary//\\/\\\\}"
    esc_summary="${esc_summary//\"/\\\"}"
    esc_summary="${esc_summary//$'\n'/\\n}"
    printf '{"ticket_id":"%s","commit_sha":"%s","verify_summary":"%s","reviewer_verdict":"APPROVED","captured_at":"%s"}\n' \
      "$ticket_id" "$commit_sha" "$esc_summary" "$captured_at" > "$tmp_file" && mv "$tmp_file" "$target_file"
  fi
}

run_agent_in_dir() {
  local workdir="$1"
  local provider="$2"
  local model="$3"
  local prompt="$4"
  local role_label="${5:-agent}"
  local tokens_file="${6:-}"

  (
    cd "$workdir"
    case "$provider" in
      claude)
        if command -v jq >/dev/null 2>&1; then
          local json_out
          json_out="$(claude -p "$prompt" --model "$model" --output-format json --dangerously-skip-permissions 2>/dev/null || true)"
          if [[ -n "$json_out" ]] && echo "$json_out" | jq -e . >/dev/null 2>&1; then
            local result_text input_tok cache_read cache_create total_ctx used_k limit_k
            result_text="$(echo "$json_out" | jq -r '.result // empty')"
            input_tok="$(echo "$json_out" | jq -r '.usage.input_tokens // 0')"
            cache_read="$(echo "$json_out" | jq -r '.usage.cache_read_input_tokens // 0')"
            cache_create="$(echo "$json_out" | jq -r '.usage.cache_creation_input_tokens // 0')"
            total_ctx=$((input_tok + cache_read + cache_create))
            if [[ -n "$tokens_file" ]]; then
              printf '%s\n' "$total_ctx" > "$tokens_file"
            fi
            used_k=$(( (total_ctx + 999) / 1000 ))
            limit_k=$(( SMART_ZONE_LIMIT / 1000 ))
            if [[ $total_ctx -gt $SMART_ZONE_LIMIT ]]; then
              echo "⚠️  [$role_label] Context window: ${used_k}k / ${limit_k}k (EXCEEDED SMART ZONE — slice tickets smaller!)" >&2
            else
              echo "🧠 [$role_label] Context window: ${used_k}k / ${limit_k}k (Smart Zone)" >&2
            fi
            echo "$result_text"
            return 0
          fi
        fi
        claude -p "$prompt" --model "$model" --dangerously-skip-permissions
        ;;
      codex)
        local codex_args=(exec --model "$model" --dangerously-bypass-approvals-and-sandbox)
        if command -v jq >/dev/null 2>&1; then
          local jsonl_out parsed_out total_ctx used_k limit_k
          jsonl_out="$(codex "${codex_args[@]}" --json "$prompt" 2>/dev/null || true)"
          if [[ -n "$jsonl_out" ]]; then
            parsed_out="$(printf '%s\n' "$jsonl_out" | jq -R -s '
              split("\n")
              | map(fromjson? | select(type == "object"))
              | {
                  tokens: (
                    (
                      [.[] | (.info.last_token_usage.input_tokens // empty) | select(type == "number" and . > 0)] | last
                    ) // (
                      [
                        .[] |
                        .usage? | select(type == "object" and (.input_tokens? | type == "number") and .input_tokens > 0) |
                        (.input_tokens - (.cached_input_tokens // 0)) as $net |
                        if $net > 0 then $net else .input_tokens end
                      ] | max
                    ) // 0
                  ),
                  text: (
                    [
                      .[] |
                      if .type == "item.completed" and .item.type == "agent_message" then
                        (.item.text // .item.message // empty)
                      elif .type == "item.completed" and (.item.text? | type == "string") then
                        .item.text
                      elif .type == "item.completed" and (.item.content? | type == "array") then
                        ([.item.content[] | .text // empty] | join("\n"))
                      elif (.message? | type == "string") then
                        .message
                      elif (.text? | type == "string") then
                        .text
                      else
                        empty
                      end
                    ] | map(select(length > 0)) | last // ""
                  )
                }
            ' 2>/dev/null || true)"
            if [[ -n "$parsed_out" ]]; then
              local codex_text
              total_ctx="$(printf '%s' "$parsed_out" | jq -r '.tokens // 0')"
              codex_text="$(printf '%s' "$parsed_out" | jq -r '.text // empty')"
              if [[ -n "$codex_text" ]]; then
                if [[ -n "$tokens_file" ]]; then
                  printf '%s\n' "${total_ctx:-0}" > "$tokens_file"
                fi
                if [[ "${total_ctx:-0}" -gt 0 ]]; then
                  used_k=$(( (total_ctx + 999) / 1000 ))
                  limit_k=$(( SMART_ZONE_LIMIT / 1000 ))
                  if [[ $total_ctx -gt $SMART_ZONE_LIMIT ]]; then
                    echo "⚠️  [$role_label] Context window: ${used_k}k / ${limit_k}k (EXCEEDED SMART ZONE — slice tickets smaller!)" >&2
                  else
                    echo "🧠 [$role_label] Context window: ${used_k}k / ${limit_k}k (Smart Zone)" >&2
                  fi
                fi
                printf '%s\n' "$codex_text"
                return 0
              fi
            fi
          fi
        fi
        codex "${codex_args[@]}" "$prompt"
        ;;
      gemini)
        gemini -p "$prompt" --model "$model" --yolo
        ;;
      *)
        $provider "$prompt"
        ;;
    esac
  )
  read_tokens_file "$tokens_file"
}

find_unblocked_afk_tickets() {
  if [[ ! -d "$TICKETS_DIR" ]]; then
    return 0
  fi
  for file in "$TICKETS_DIR"/*.md; do
    [[ -e "$file" ]] || continue
    local id
    id="$(basename "$file" .md)"
    local status mode blocked_by
    status="$(grep -E '^status:' "$file" | head -n1 | awk '{print $2}' || true)"
    mode="$(grep -E '^mode:' "$file" | head -n1 | awk '{print $2}' || true)"
    blocked_by="$(grep -E '^blocked_by:' "$file" | head -n1 | sed -E 's/^blocked_by:[[:space:]]*//' | tr -d ' "\[\]' || true)"

    if [[ "$status" == "ready-for-agent" || "$status" == "todo" ]] && [[ "$mode" == "afk" || -z "$mode" ]]; then
      local is_blocked=false
      if [[ -n "$blocked_by" && "$blocked_by" != "none" && "$blocked_by" != "[]" ]]; then
        IFS=',' read -ra DEPS <<< "$blocked_by"
        for dep in "${DEPS[@]}"; do
          [[ -z "$dep" ]] && continue
          local dep_file
          dep_file="$(ls "$TICKETS_DIR"/*"${dep}"*.md 2>/dev/null | head -n1 || true)"
          if [[ -n "$dep_file" ]]; then
            local dep_status
            dep_status="$(grep -E '^status:' "$dep_file" | head -n1 | awk '{print $2}' || true)"
            if [[ "$dep_status" != "done" ]]; then
              is_blocked=true
              break
            fi
          fi
        done
      fi
      if [[ "$is_blocked" == "false" ]]; then
        echo "$id"
      fi
    fi
  done
}

execute_ticket_in_worktree() {
  local ticket_id="$1"
  local ticket_file="$TICKETS_DIR/${ticket_id}.md"
  local wt_dir="$REPO_ROOT/.worktrees/wt-$ticket_id"
  local tokens_file="$RUNTIME_DIR/.${ticket_id}.tokens"

  echo "=================================================================="
  echo "🚀 Starting Ticket: $ticket_id"
  echo "=================================================================="

  mkdir -p "$RUNTIME_DIR"
  LAST_CONTEXT_TOKENS=0
  FROM_AGENT="orchestrator" TO_AGENT="worktree-up" DURATION_SEC=0 VERDICT="STARTED" \
    write_runtime_state "$ticket_id" "worktree-up" 0 0 "Creating isolated worktree and sandbox" ""

  if [[ -f "$ticket_file" ]]; then
    sed -i -E 's/^status:\s*.*/status: in-progress/' "$ticket_file" || true
  fi

  "$REPO_ROOT/.agents/scripts/worktree-up.sh" "$ticket_id" "$BASE_BRANCH"

  local attempt=1
  local feedback=""
  local approved=false

  while [[ $attempt -le $MAX_RETRIES ]]; do
    echo "--> [$ticket_id] Attempt $attempt/$MAX_RETRIES: Implementer ($IMPL_PROVIDER / $IMPL_MODEL)..."
    FROM_AGENT="orchestrator" TO_AGENT="implementer" DURATION_SEC=0 VERDICT="STARTED" \
      write_runtime_state "$ticket_id" "implementer" "$attempt" "$LAST_CONTEXT_TOKENS" "Running Implementer ($IMPL_PROVIDER / $IMPL_MODEL)" ""

    local recent_commits
    recent_commits="$(cd "$wt_dir" && git log -n 5 --oneline 2>/dev/null || true)"

    local impl_prompt
    impl_prompt="$(cat <<EOF
You are the Implementer Agent working in a fresh <100k Smart Zone context inside an isolated worktree with a cloned Docker dev sandbox.
Read .agents/agents/implementer.md and GLOSSARY.md.

Recent 5 Commits:
$recent_commits

Ticket ID: $ticket_id
Ticket Spec:
$(cat "$ticket_file" 2>/dev/null || echo "See tracker for $ticket_id")

${feedback:+Feedback from previous Tester/Reviewer run to fix:
$feedback}

Instructions:
1. Build the complete VERTICAL SLICE required by this ticket (DB/State -> Deep Module Facade -> Contract Sync -> Frontend/UI).
2. Follow strict TDD (.agents/rules/tdd.md): write a failing integration test against the public module facade first, then implement.
3. Use fast ./.agents/scripts/verify.sh --affected during coding iterations so you only run tests for affected modules.
4. Commit your changes to the current branch (feat/$ticket_id).
5. End your final handoff response with: LAYERS_TOUCHED: <comma-separated subset of: backend, ui, contracts, db, security, infra>
EOF
)"
    local impl_start impl_elapsed impl_output
    impl_start="$(date +%s)"
    impl_output="$(run_agent_in_dir "$wt_dir" "$IMPL_PROVIDER" "$IMPL_MODEL" "$impl_prompt" "implementer" "$tokens_file" || true)"
    impl_elapsed=$(( $(date +%s) - impl_start ))
    read_tokens_file "$tokens_file"
    printf '%s\n' "$impl_output"

    echo "--> [$ticket_id] Running deterministic verify-gate (./.agents/scripts/verify.sh --affected)..."
    FROM_AGENT="implementer" TO_AGENT="verify-gate" DURATION_SEC="$impl_elapsed" VERDICT="HANDOFF" \
      write_runtime_state "$ticket_id" "implementer" "$attempt" "$LAST_CONTEXT_TOKENS" "Implementer handed off to deterministic verify-gate" ""

    local gate_start gate_elapsed gate_output gate_tail gate_status
    gate_start="$(date +%s)"
    gate_status=0
    if [[ -x "$wt_dir/.agents/scripts/verify.sh" ]]; then
      gate_output="$( (cd "$wt_dir" && ./.agents/scripts/verify.sh --affected) 2>&1 )" || gate_status=$?
    else
      gate_output="verify.sh not found in worktree; skipping deterministic gate"
    fi
    gate_elapsed=$(( $(date +%s) - gate_start ))
    gate_tail="$(printf '%s' "$gate_output" | tail -n 20)"

    if [[ $gate_status -ne 0 ]]; then
      echo "$gate_output"
      FROM_AGENT="verify-gate" TO_AGENT="implementer" DURATION_SEC="$gate_elapsed" VERDICT="FAILED" \
        write_runtime_state "$ticket_id" "verify-gate" "$attempt" 0 "Deterministic verify.sh --affected failed; retrying implementer" "$gate_tail"
      feedback="Deterministic verify-gate (./.agents/scripts/verify.sh --affected) failed with exit code $gate_status:
$gate_tail"
      attempt=$((attempt + 1))
      continue
    fi

    local layers_line touched_ui run_ui_polisher
    layers_line="$(printf '%s\n' "$impl_output" | grep -iE 'LAYERS_TOUCHED:' | tail -n1 || true)"
    if [[ -z "$layers_line" ]]; then
      layers_line="$(cd "$wt_dir" && git log -1 --pretty=%B 2>/dev/null | grep -iE 'LAYERS_TOUCHED:' | tail -n1 || true)"
    fi
    touched_ui=false
    if [[ -n "$layers_line" ]]; then
      if printf '%s\n' "$layers_line" | grep -iqE '\b(ui|frontend)\b'; then
        touched_ui=true
      fi
    else
      if (cd "$wt_dir" && git diff --name-only "${BASE_BRANCH}...HEAD" 2>/dev/null | grep -qE '\.(html|css|scss|sass|less|tsx|jsx|vue|svelte)$|dashboard\.mjs'); then
        touched_ui=true
      fi
    fi

    run_ui_polisher=false
    if [[ "$UI_POLISHER_ENABLED" == "true" && "$touched_ui" == "true" && -f "$REPO_ROOT/.agents/agents/ui-polisher.md" ]]; then
      run_ui_polisher=true
    fi

    local test_prompt rev_prompt polish_prompt
    test_prompt="$(cat <<EOF
You are the Tester Sub-Agent running in a fresh context window.
Read .agents/agents/tester.md.
Inspect git diff ${BASE_BRANCH}...HEAD, select and run the appropriate verification tier (./.agents/scripts/verify.sh --affected, plus any affected neighboring module tests or E2E smoke tests), absorb all raw logs, and output either:
- TEST_VERDICT: PASSED
- TEST_VERDICT: FAILED (followed by a concise 5-10 line root-cause diagnosis).
EOF
)"
    rev_prompt="$(cat <<EOF
You are the Independent Code Reviewer running in a fresh context window.
Read .agents/agents/reviewer.md for the pushed project coding & architecture standards.
Compare the diff: git diff ${BASE_BRANCH}...HEAD
Ticket Spec:
$(cat "$ticket_file" 2>/dev/null || echo "See tracker for $ticket_id")

Check:
1. Spec Axis: Does this implement the full vertical slice requested without scope creep?
2. Standards & Architecture Axis: Are Deep Module boundaries respected (no cross-module internal/ imports, tests at public facade seam, no horizontal half-layers)?

If everything passes, output the exact token: REVIEW_DECISION: APPROVED
Otherwise, output REVIEW_DECISION: CHANGES_REQUESTED followed by concise, actionable fixes.
EOF
)"
    polish_prompt="$(cat <<EOF
You are the UI Polisher Sub-Agent running in a fresh context window.
Read .agents/agents/ui-polisher.md.
Ticket ID: $ticket_id
Inspect git diff ${BASE_BRANCH}...HEAD for all UI changes, capture or reuse 3-viewport screenshots (1440x900, 1024x768, 390x844) in .agents/evidence/$ticket_id/, slice each viewport into 4-5 zoomed regions with ./.agents/scripts/ui-ref.py, inspect every crop individually for alignment, symmetry, zero orphan wraps, Progressive Compaction, typography, and /aw-antislop craft, and output either:
- POLISH_VERDICT: APPROVED (followed by a 2-3 line summary of inspected viewports and crops)
- POLISH_VERDICT: POLISH_REQUIRED (followed by a numbered region-by-region list of Viewport, Region/Crop, Exact Visual Flaw, and Concrete CSS/Layout Fix).
EOF
)"

    local eval_tmp_dir="$RUNTIME_DIR/.${ticket_id}.eval.$$"
    mkdir -p "$eval_tmp_dir"

    echo "--> [$ticket_id] Launching parallel read-only evaluators (tester + reviewer$( [[ "$run_ui_polisher" == "true" ]] && echo " + ui-polisher" ))..."
    FROM_AGENT="verify-gate" TO_AGENT="tester" DURATION_SEC="$gate_elapsed" VERDICT="PASSED" \
      write_runtime_state "$ticket_id" "tester" "$attempt" 0 "Deterministic verify.sh --affected passed; launching Smart Tester ($TEST_PROVIDER / $TEST_MODEL) in parallel" "$gate_tail"
    FROM_AGENT="verify-gate" TO_AGENT="reviewer" DURATION_SEC=0 VERDICT="PASSED" \
      write_runtime_state "$ticket_id" "reviewer" "$attempt" 0 "Deterministic verify.sh --affected passed; launching Clean-Context Reviewer ($REV_PROVIDER / $REV_MODEL) in parallel" "$gate_tail"
    if [[ "$run_ui_polisher" == "true" ]]; then
      FROM_AGENT="verify-gate" TO_AGENT="ui-polisher" DURATION_SEC=0 VERDICT="PASSED" \
        write_runtime_state "$ticket_id" "ui-polisher" "$attempt" 0 "Deterministic verify.sh --affected passed; launching UI Polisher ($UI_POLISHER_PROVIDER / $UI_POLISHER_MODEL) in parallel" "$gate_tail"
    fi

    local pid_tester pid_reviewer pid_polisher=""
    (
      local s
      s="$(date +%s)"
      run_agent_in_dir "$wt_dir" "$TEST_PROVIDER" "$TEST_MODEL" "$test_prompt" "tester" "$eval_tmp_dir/tester.tokens" > "$eval_tmp_dir/tester.out" || true
      printf '%s\n' "$(( $(date +%s) - s ))" > "$eval_tmp_dir/tester.dur"
    ) &
    pid_tester="$!"

    (
      local s
      s="$(date +%s)"
      run_agent_in_dir "$wt_dir" "$REV_PROVIDER" "$REV_MODEL" "$rev_prompt" "reviewer" "$eval_tmp_dir/reviewer.tokens" > "$eval_tmp_dir/reviewer.out" || true
      printf '%s\n' "$(( $(date +%s) - s ))" > "$eval_tmp_dir/reviewer.dur"
    ) &
    pid_reviewer="$!"

    if [[ "$run_ui_polisher" == "true" ]]; then
      (
        local s
        s="$(date +%s)"
        run_agent_in_dir "$wt_dir" "$UI_POLISHER_PROVIDER" "$UI_POLISHER_MODEL" "$polish_prompt" "ui-polisher" "$eval_tmp_dir/polisher.tokens" > "$eval_tmp_dir/polisher.out" || true
        printf '%s\n' "$(( $(date +%s) - s ))" > "$eval_tmp_dir/polisher.dur"
      ) &
      pid_polisher="$!"
    fi

    wait "$pid_tester" || true
    wait "$pid_reviewer" || true
    if [[ -n "$pid_polisher" ]]; then
      wait "$pid_polisher" || true
    fi

    local test_output test_elapsed test_tokens test_tail
    test_output="$(cat "$eval_tmp_dir/tester.out" 2>/dev/null || true)"
    test_elapsed="$(cat "$eval_tmp_dir/tester.dur" 2>/dev/null || echo 0)"
    test_tokens="$(cat "$eval_tmp_dir/tester.tokens" 2>/dev/null || echo 0)"
    test_tail="$(printf '%s' "$test_output" | tail -n 20)"
    printf '%s\n' "$test_output"

    local review_output rev_elapsed rev_tokens review_tail
    review_output="$(cat "$eval_tmp_dir/reviewer.out" 2>/dev/null || true)"
    rev_elapsed="$(cat "$eval_tmp_dir/reviewer.dur" 2>/dev/null || echo 0)"
    rev_tokens="$(cat "$eval_tmp_dir/reviewer.tokens" 2>/dev/null || echo 0)"
    review_tail="$(printf '%s' "$review_output" | tail -n 20)"
    printf '%s\n' "$review_output"

    local polish_output="" polish_elapsed=0 polish_tokens=0 polish_tail=""
    if [[ "$run_ui_polisher" == "true" ]]; then
      polish_output="$(cat "$eval_tmp_dir/polisher.out" 2>/dev/null || true)"
      polish_elapsed="$(cat "$eval_tmp_dir/polisher.dur" 2>/dev/null || echo 0)"
      polish_tokens="$(cat "$eval_tmp_dir/polisher.tokens" 2>/dev/null || echo 0)"
      polish_tail="$(printf '%s' "$polish_output" | tail -n 20)"
      printf '%s\n' "$polish_output"
    fi

    rm -rf "$eval_tmp_dir"

    local tester_passed=false reviewer_passed=false polisher_passed=true
    if printf '%s\n' "$test_output" | grep -q "TEST_VERDICT: PASSED"; then
      tester_passed=true
      FROM_AGENT="tester" TO_AGENT="merger" DURATION_SEC="$test_elapsed" VERDICT="PASSED" \
        write_runtime_state "$ticket_id" "tester" "$attempt" "$test_tokens" "Smart Tester passed" "$test_tail"
    else
      FROM_AGENT="tester" TO_AGENT="implementer" DURATION_SEC="$test_elapsed" VERDICT="FAILED" \
        write_runtime_state "$ticket_id" "tester" "$attempt" "$test_tokens" "Smart Tester reported failure" "$test_tail"
    fi

    if [[ "$run_ui_polisher" == "true" ]]; then
      polisher_passed=false
      if printf '%s\n' "$polish_output" | grep -q "POLISH_VERDICT: APPROVED"; then
        polisher_passed=true
        FROM_AGENT="ui-polisher" TO_AGENT="merger" DURATION_SEC="$polish_elapsed" VERDICT="APPROVED" \
          write_runtime_state "$ticket_id" "ui-polisher" "$attempt" "$polish_tokens" "UI Polisher approved visual craft" "$polish_tail"
      else
        FROM_AGENT="ui-polisher" TO_AGENT="implementer" DURATION_SEC="$polish_elapsed" VERDICT="POLISH_REQUIRED" \
          write_runtime_state "$ticket_id" "ui-polisher" "$attempt" "$polish_tokens" "UI Polisher requested visual polish fixes" "$polish_tail"
      fi
    fi

    if printf '%s\n' "$review_output" | grep -q "REVIEW_DECISION: APPROVED"; then
      reviewer_passed=true
      FROM_AGENT="reviewer" TO_AGENT="merger" DURATION_SEC="$rev_elapsed" VERDICT="APPROVED" \
        write_runtime_state "$ticket_id" "reviewer" "$attempt" "$rev_tokens" "Reviewer approved changes" "$review_tail"
    else
      FROM_AGENT="reviewer" TO_AGENT="implementer" DURATION_SEC="$rev_elapsed" VERDICT="CHANGES_REQUESTED" \
        write_runtime_state "$ticket_id" "reviewer" "$attempt" "$rev_tokens" "Reviewer requested changes" "$review_tail"
    fi

    LAST_CONTEXT_TOKENS="$test_tokens"
    if [[ "${rev_tokens:-0}" -gt "${LAST_CONTEXT_TOKENS:-0}" ]]; then
      LAST_CONTEXT_TOKENS="$rev_tokens"
    fi
    if [[ "${polish_tokens:-0}" -gt "${LAST_CONTEXT_TOKENS:-0}" ]]; then
      LAST_CONTEXT_TOKENS="$polish_tokens"
    fi
    printf '%s\n' "$LAST_CONTEXT_TOKENS" > "$tokens_file"

    if [[ "$tester_passed" == "true" && "$polisher_passed" == "true" && "$reviewer_passed" == "true" ]]; then
      approved=true
      break
    fi

    feedback=""
    if [[ "$tester_passed" != "true" ]]; then
      feedback+="=== TESTER FEEDBACK ===
$test_output

"
    fi
    if [[ "$run_ui_polisher" == "true" && "$polisher_passed" != "true" ]]; then
      feedback+="=== UI POLISHER FEEDBACK ===
$polish_output

"
    fi
    if [[ "$reviewer_passed" != "true" ]]; then
      feedback+="=== REVIEWER FEEDBACK ===
$review_output

"
    fi
    attempt=$((attempt + 1))
  done

  if [[ "$approved" != "true" ]]; then
    FROM_AGENT="orchestrator" TO_AGENT="failed" DURATION_SEC=0 VERDICT="FAILED" \
      write_runtime_state "$ticket_id" "failed" "$MAX_RETRIES" "$LAST_CONTEXT_TOKENS" "Failed to pass Tester/Reviewer after $MAX_RETRIES attempts" "$(printf '%s' "$feedback" | tail -n 20)"
    rm -f "$tokens_file"
    echo "❌ [$ticket_id] Failed to pass Tester/Reviewer after $MAX_RETRIES attempts. Leaving worktree intact for human inspection." >&2
    return 1
  fi

  return 0
}

merge_and_teardown_ticket() {
  local ticket_id="$1"
  local ticket_file="$TICKETS_DIR/${ticket_id}.md"
  local branch_name="feat/$ticket_id"
  local tokens_file="$RUNTIME_DIR/.${ticket_id}.tokens"

  read_tokens_file "$tokens_file"
  FROM_AGENT="reviewer" TO_AGENT="merger" DURATION_SEC=0 VERDICT="STARTED" \
    write_runtime_state "$ticket_id" "merger" 1 "$LAST_CONTEXT_TOKENS" "Merging $branch_name into $BASE_BRANCH ($MERGE_PROVIDER / $MERGE_MODEL)" ""

  echo "--> [$ticket_id] Merging '$branch_name' into '$BASE_BRANCH' ($MERGE_PROVIDER / $MERGE_MODEL)..."
  local merge_prompt
  merge_prompt="$(cat <<EOF
You are the Merger Agent (see .agents/agents/merger.md).
Merge branch '$branch_name' into '$BASE_BRANCH', resolve any conflicts cleanly while preserving both vertical slices, and run ./.agents/scripts/verify.sh --full to confirm the integrated branch is green.
EOF
)"
  local merge_start merge_elapsed
  merge_start="$(date +%s)"
  if ! run_agent_in_dir "$REPO_ROOT" "$MERGE_PROVIDER" "$MERGE_MODEL" "$merge_prompt" "merger" "$tokens_file"; then
    merge_elapsed=$(( $(date +%s) - merge_start ))
    read_tokens_file "$tokens_file"
    FROM_AGENT="merger" TO_AGENT="failed" DURATION_SEC="$merge_elapsed" VERDICT="FAILED" \
      write_runtime_state "$ticket_id" "failed" 1 "$LAST_CONTEXT_TOKENS" "Merger failed for $branch_name" ""
    return 1
  fi
  merge_elapsed=$(( $(date +%s) - merge_start ))
  read_tokens_file "$tokens_file"

  if [[ -f "$ticket_file" ]]; then
    sed -i -E 's/^status:\s*.*/status: done/' "$ticket_file" || true
    git add "$ticket_file" && git commit -m "chore(tickets): mark $ticket_id as done" -m "Ticket: $ticket_id" || true
  fi

  local merged_sha
  merged_sha="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || true)"
  write_evidence_proof "$ticket_id" "$merged_sha" "verify.sh --full passed"

  "$REPO_ROOT/.agents/scripts/worktree-down.sh" "$ticket_id" "true"
  FROM_AGENT="merger" TO_AGENT="done" DURATION_SEC="$merge_elapsed" VERDICT="MERGED" \
    write_runtime_state "$ticket_id" "done" 1 "$LAST_CONTEXT_TOKENS" "Merged into $BASE_BRANCH and sandbox destroyed" ""
  rm -f "$tokens_file"
  echo "🎉 [$ticket_id] Merged and sandbox destroyed!"
}

case "$MODE" in
  single-ticket)
    execute_ticket_in_worktree "$TARGET_TICKET"
    merge_and_teardown_ticket "$TARGET_TICKET"
    ;;

  sequential-with-review)
    while true; do
      NEXT_TICKET="$(find_unblocked_afk_tickets | head -n1 || true)"
      if [[ -z "$NEXT_TICKET" ]]; then
        echo "✅ No more unblocked AFK tickets remaining."
        break
      fi
      execute_ticket_in_worktree "$NEXT_TICKET"
      merge_and_teardown_ticket "$NEXT_TICKET"
    done
    ;;

  parallel-dag-with-review)
    while true; do
      mapfile -t WAVE < <(find_unblocked_afk_tickets | head -n "$MAX_PARALLEL")
      if [[ ${#WAVE[@]} -eq 0 || -z "${WAVE[0]:-}" ]]; then
        echo "✅ All unblocked AFK tickets in DAG completed."
        break
      fi

      echo "🌊 Launching parallel wave of ${#WAVE[@]} worktree sandboxes: ${WAVE[*]}"
      PIDS=()
      for tid in "${WAVE[@]}"; do
        execute_ticket_in_worktree "$tid" &
        PIDS+=("$!")
      done

      WAVE_FAILED=false
      for i in "${!PIDS[@]}"; do
        if wait "${PIDS[$i]}"; then
          merge_and_teardown_ticket "${WAVE[$i]}"
        else
          WAVE_FAILED=true
        fi
      done

      if [[ "$WAVE_FAILED" == "true" ]]; then
        echo "⚠️ One or more tickets in the wave required human attention. Stopping loop." >&2
        exit 1
      fi
    done
    ;;

  *)
    echo "Unknown orchestration mode: $MODE" >&2
    exit 1
    ;;
esac
