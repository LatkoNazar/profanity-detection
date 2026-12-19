---
name: aw-update-agents
description: "Update installed skills, agent hooks, rules, and scripts to the latest version from git."
argument-hint: "[--global]"
disable-model-invocation: true
---

# Update Project Agents (`/aw-update-agents`)

Keep your repository's skills, internal rules, agent hooks, safety guards, and runner scripts synchronized with the latest version of `agents-workflow` without breaking your custom project configurations.

---

## When to Run

- Whenever you update the upstream `agents-workflow` repository.
- When new sub-agent personas (e.g. `security-auditor`, `web-performance-auditor`) or rules are added.
- When safety hooks, dashboard, or verification scripts are improved.

---

## What It Updates (Safely)

1. **Skills:** Pulls the latest `SKILL.md` definitions into your project (or globally if `--global` is passed) via `npx -y skills add https://github.com/LatkoNazar/agents-workflow --all -y`.
2. **Core Safety & Runner Scripts:** Updates `setup-hooks.sh`, `hook-pre-bash.sh`, `hook-pre-edit.sh`, `hook-stop-verify.sh`, `runtime-state.sh`, `dashboard.mjs`, `ui-ref.py`, `lint-ui.sh`, and `update-agents.sh` in `.agents/scripts/`.
3. **Internal Rules & New Agent Personas:** Syncs `.agents/rules/*.md` and automatically copies any newly added sub-agents from templates into `.agents/agents/` (never overwriting agents you have customized).
4. **Agent Hooks Sync:** Re-runs `setup-hooks.sh` to ensure **Claude Code** (`.claude/settings.json`), **Codex CLI** (`.codex/hooks.json`), **Gemini CLI** (`.gemini/settings.json`), **Cursor** (`.cursor/hooks.json`), and **Devin CLI** (`.devin/hooks.v1.json`) have the latest hook rules.
5. **Never Overwrites Project Config:** Leaves your `.agents/workflow.json`, database configurations, and custom verification rules in `verify.sh` intact.

---

## Execution

Run the updater script in the target repository root (falling back to this skill's co-located `./scripts/update-agents.sh` if `.agents/scripts/update-agents.sh` has not been synced yet):

```bash
if [[ -x "./.agents/scripts/update-agents.sh" ]]; then
  ./.agents/scripts/update-agents.sh
elif [[ -x "<skill-dir>/scripts/update-agents.sh" ]]; then
  "<skill-dir>/scripts/update-agents.sh"
else
  npx -y skills add https://github.com/LatkoNazar/agents-workflow --all -y
  if [[ -x "./.agents/scripts/setup-hooks.sh" ]]; then
    ./.agents/scripts/setup-hooks.sh
  fi
fi
```

Report the updated components and newly available skills/sub-agents back to the user.
