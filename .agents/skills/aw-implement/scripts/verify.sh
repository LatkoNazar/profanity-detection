#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# verify.sh — Smart Vertical Slice Feedback Loop (with Anti-Log-Bloat)
# Modes:
#   ./.agents/scripts/verify.sh --affected        (Fast: only git-modified modules)
#   ./.agents/scripts/verify.sh --module <name>   (Fast: only a specific module)
#   ./.agents/scripts/verify.sh --contracts-only  (Sync Backend <-> Frontend types)
#   ./.agents/scripts/verify.sh --full            (Full repo verification before merge)
# ==============================================================================

MODE="affected"
TARGET_MODULE=""
COMMENT_LINT_BASE_REF="${BASE_REF:-}"
BASE_REF="${BASE_REF:-main}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --affected)
      MODE="affected"
      shift
      ;;
    --module)
      if [[ $# -lt 2 || -z "$2" || "$2" == --* ]]; then
        printf 'Usage: %s --module <name>\n' "$0" >&2
        exit 2
      fi
      MODE="module"
      TARGET_MODULE="$2"
      shift 2
      ;;
    --contracts-only)
      MODE="contracts-only"
      shift
      ;;
    --full)
      MODE="full"
      shift
      ;;
    *)
      shift
      ;;
  esac
done

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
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

run_step() {
  local label="$1"
  shift
  local log_file
  log_file="$(mktemp)"
  local start_ts
  start_ts="$(date +%s)"

  if "$@" >"$log_file" 2>&1; then
    local elapsed=$(( $(date +%s) - start_ts ))
    echo "✅ $label (${elapsed}s)"
    rm -f "$log_file"
    return 0
  else
    local exit_code=$?
    local elapsed=$(( $(date +%s) - start_ts ))
    echo "❌ $label FAILED (${elapsed}s) — showing last 80 lines:" >&2
    echo "------------------------------------------------------------------" >&2
    tail -n 80 "$log_file" >&2
    echo "------------------------------------------------------------------" >&2
    rm -f "$log_file"
    return "$exit_code"
  fi
}

# Detect modified vertical modules from git diff (working tree + branch commits)
CHANGED_FILES="$( { git diff --name-only "$BASE_REF"...HEAD 2>/dev/null || true; git diff --name-only HEAD 2>/dev/null || true; } | sort -u )"

AFFECTED_BACKEND_MODULES=()
AFFECTED_FRONTEND_FEATURES=()

if [[ "$MODE" == "module" && -n "$TARGET_MODULE" ]]; then
  [[ -d "backend/src/modules/$TARGET_MODULE" ]] && AFFECTED_BACKEND_MODULES+=("backend/src/modules/$TARGET_MODULE")
  [[ -d "src/modules/$TARGET_MODULE" ]] && AFFECTED_BACKEND_MODULES+=("src/modules/$TARGET_MODULE")
  [[ -d "frontend/src/features/$TARGET_MODULE" ]] && AFFECTED_FRONTEND_FEATURES+=("frontend/src/features/$TARGET_MODULE")
  [[ -d "src/features/$TARGET_MODULE" ]] && AFFECTED_FRONTEND_FEATURES+=("src/features/$TARGET_MODULE")
elif [[ "$MODE" == "affected" && -n "$CHANGED_FILES" ]]; then
  while IFS= read -r mod; do
    [[ -n "$mod" && -d "$mod" ]] && AFFECTED_BACKEND_MODULES+=("$mod")
  done < <(echo "$CHANGED_FILES" | grep -oE '^(backend/)?src/modules/[^/]+' | sort -u || true)

  while IFS= read -r feat; do
    [[ -n "$feat" && -d "$feat" ]] && AFFECTED_FRONTEND_FEATURES+=("$feat")
  done < <(echo "$CHANGED_FILES" | grep -oE '^(frontend/)?src/features/[^/]+' | sort -u || true)
fi

# 1. Deep Module Boundary, Anti-Cheat Bar & Optional UI Linter
check_boundaries() {
  if [[ -x ".agents/scripts/setup-hooks.sh" ]]; then
    ./.agents/scripts/setup-hooks.sh >/dev/null 2>&1 || true
  fi
  if git grep -nE '(from|import).*modules/[^/]+/internal' -- ':!*.agents/*' 2>/dev/null; then
    echo "Direct import from a module's internal/ directory detected! Import only from its public facade."
    return 1
  fi
  # Constraint-Driven Anti-Cheat: forbid newly added @ts-ignore, eslint-disable, type: ignore, or .skip/.only in diff
  if git diff "$BASE_REF"...HEAD -- ':!*.agents/*' 2>/dev/null | grep -E '^\+.*(@ts-ignore|@ts-expect-error|eslint-disable|type:\s*ignore|noqa|\b(it|test|describe)\.(skip|only)\b)'; then
    echo "Quality-Bar Lowering Detected: Do not silence typecheckers/linters (@ts-ignore, eslint-disable, type: ignore) or skip tests (.skip/.only)!"
    return 1
  fi
  if [[ -x ".agents/scripts/lint-ui.sh" ]]; then
    ./.agents/scripts/lint-ui.sh
  fi
  return 0
}
run_step "[1/4] Deep Module boundary, Anti-Cheat & UI check" check_boundaries

COMMENT_LINTER="./.agents/scripts/lint-comments.sh"
if [[ "$MODE" != "contracts-only" && ( -e "$COMMENT_LINTER" || -L "$COMMENT_LINTER" ) ]]; then
  if [[ ! -f "$COMMENT_LINTER" || ! -x "$COMMENT_LINTER" ]]; then
    printf 'Comment lint adapter must be an executable file: %s\n' "$COMMENT_LINTER" >&2
    exit 1
  fi
  comment_lint_args=("--$MODE")
  if [[ "$MODE" == "module" ]]; then
    comment_lint_args+=("$TARGET_MODULE")
  fi
  run_step "Code comment lint ($MODE)" env BASE_REF="$COMMENT_LINT_BASE_REF" "$COMMENT_LINTER" "${comment_lint_args[@]}"
fi

# 2. Backend Tests (Affected module vs Full)
if [[ "$MODE" != "contracts-only" ]]; then
  run_backend_tests() {
    if [[ -f "pyproject.toml" || -f "backend/pyproject.toml" ]]; then
      if [[ "$MODE" != "full" && ${#AFFECTED_BACKEND_MODULES[@]} -gt 0 ]]; then
        pytest "${AFFECTED_BACKEND_MODULES[@]}" -q
      else
        (cd backend 2>/dev/null || true; pytest -q)
      fi
    elif [[ -f "go.mod" ]]; then
      go test ./...
    elif [[ -f "package.json" ]] && grep -q '"test:backend"' package.json; then
      npm run test:backend
    fi
  }
  run_step "[2/4] Backend integration tests ($MODE)" run_backend_tests
fi

# 3. Contract Sync
sync_contracts() {
  if [[ -f "package.json" ]] && grep -q '"contracts:sync"' package.json; then
    npm run contracts:sync
  fi
}
run_step "[3/4] Contract sync (Backend <-> Frontend)" sync_contracts

if [[ "$MODE" == "contracts-only" ]]; then
  exit 0
fi

# 4. Frontend Typecheck & Tests (Affected vs Full)
run_frontend_checks() {
  if [[ -f "frontend/package.json" ]]; then
    (
      cd frontend
      npm run typecheck
      if [[ "$MODE" != "full" && ${#AFFECTED_FRONTEND_FEATURES[@]} -gt 0 ]]; then
        npx vitest related "${AFFECTED_FRONTEND_FEATURES[@]#frontend/}" --run
      else
        npm test -- --run
      fi
    )
  elif [[ -f "package.json" ]]; then
    if grep -q '"typecheck"' package.json; then
      npm run typecheck
    fi
    if grep -q '"test"' package.json; then
      npm test -- --run
    fi
  fi
}
run_step "[4/4] Frontend typecheck & tests ($MODE)" run_frontend_checks
