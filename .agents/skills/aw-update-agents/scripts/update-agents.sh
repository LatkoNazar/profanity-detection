#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
cd "$REPO_ROOT"

echo "🔄 Updating agents-workflow in $REPO_ROOT..."

if command -v npx >/dev/null 2>&1; then
  echo "📦 Fetching latest skills from https://github.com/LatkoNazar/agents-workflow..."
  npx -y skills add https://github.com/LatkoNazar/agents-workflow --all -y >/dev/null 2>&1 || {
    echo "⚠️  npx skills update returned non-zero, continuing with local skills..."
  }
fi

SKILLS_ROOT=""
CANDIDATE_SKILL_ROOTS=(
  "$REPO_ROOT/.agents/skills"
  "$REPO_ROOT/.claude/skills"
  "$HOME/.claude/skills"
  "$HOME/.agents/skills"
)

for root in "${CANDIDATE_SKILL_ROOTS[@]}"; do
  if [[ -d "$root/aw-init-agents/templates" || -d "$root/init-agents/templates" ]]; then
    SKILLS_ROOT="$root"
    break
  fi
done

sync_script() {
  local primary_src="$1"
  local fallback_src="$2"
  local dest_name="$3"
  local dest="$REPO_ROOT/.agents/scripts/$dest_name"
  local src=""

  if [[ -f "$primary_src" ]]; then
    src="$primary_src"
  elif [[ -n "$fallback_src" && -f "$fallback_src" ]]; then
    src="$fallback_src"
  fi

  if [[ -n "$src" ]]; then
    if [[ ! "$src" -ef "$dest" ]]; then
      cp "$src" "$dest"
    fi
    chmod +x "$dest" 2>/dev/null || true
  fi
}

if [[ -n "$SKILLS_ROOT" ]]; then
  echo "📂 Found installed skills at: $SKILLS_ROOT"

  TEMPLATES_DIR="$SKILLS_ROOT/aw-init-agents/templates"
  if [[ ! -d "$TEMPLATES_DIR" && -d "$SKILLS_ROOT/init-agents/templates" ]]; then
    TEMPLATES_DIR="$SKILLS_ROOT/init-agents/templates"
  fi

  LEGACY_SCRIPTS_DIR="$TEMPLATES_DIR/scripts"

  mkdir -p "$REPO_ROOT/.agents/scripts"
  sync_script "$SKILLS_ROOT/aw-dashboard/scripts/dashboard.mjs" "$LEGACY_SCRIPTS_DIR/dashboard.mjs" "dashboard.mjs"
  sync_script "$SKILLS_ROOT/aw-update-agents/scripts/update-agents.sh" "$LEGACY_SCRIPTS_DIR/update-agents.sh" "update-agents.sh"
  sync_script "$SKILLS_ROOT/aw-ui-from-reference/scripts/ui-ref.py" "$LEGACY_SCRIPTS_DIR/ui-ref.py" "ui-ref.py"
  sync_script "$SKILLS_ROOT/aw-antislop/scripts/lint-ui.sh" "$LEGACY_SCRIPTS_DIR/lint-ui.sh" "lint-ui.sh"
  sync_script "$SKILLS_ROOT/aw-implement/scripts/runtime-state.sh" "$LEGACY_SCRIPTS_DIR/runtime-state.sh" "runtime-state.sh"

  for hook_script in setup-hooks.sh hook-pre-bash.sh hook-pre-edit.sh hook-prompt-route.sh hook-stop-verify.sh; do
    sync_script "$TEMPLATES_DIR/hooks/$hook_script" "$LEGACY_SCRIPTS_DIR/$hook_script" "$hook_script"
  done

  if [[ -d "$TEMPLATES_DIR/rules" ]]; then
    mkdir -p "$REPO_ROOT/.agents/rules"
    for r in "$TEMPLATES_DIR/rules"/*.md; do
      if [[ -f "$r" ]]; then
        rname="$(basename "$r")"
        cp "$r" "$REPO_ROOT/.agents/rules/$rname"
      fi
    done
  fi

  if [[ -d "$TEMPLATES_DIR/agents" ]]; then
    mkdir -p "$REPO_ROOT/.agents/agents"
    for a in "$TEMPLATES_DIR/agents"/*.md; do
      if [[ -f "$a" ]]; then
        aname="$(basename "$a")"
        if [[ ! -f "$REPO_ROOT/.agents/agents/$aname" ]]; then
          cp "$a" "$REPO_ROOT/.agents/agents/$aname"
          echo "✨ Added new agent: .agents/agents/$aname"
        fi
      fi
    done
  fi
else
  echo "ℹ️  Installed skills directory not found locally. To re-fetch skills directly:"
  echo "   npx skills add https://github.com/LatkoNazar/agents-workflow --all -y"
fi

if [[ -x "$REPO_ROOT/.agents/scripts/setup-hooks.sh" ]]; then
  "$REPO_ROOT/.agents/scripts/setup-hooks.sh"
fi

echo "✅ agents-workflow successfully updated to latest version!"
