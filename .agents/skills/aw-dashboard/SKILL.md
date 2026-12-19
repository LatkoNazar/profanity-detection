---
name: aw-dashboard
description: "Launch read-only live web UI to visualize ticket DAG, complexity metrics, active worktrees & Smart Zone telemetry."
argument-hint: "[--port 4321]"
disable-model-invocation: true
---

# Live DAG & Execution Monitor Dashboard (`/aw-dashboard`)

Launch the zero-dependency, read-only web UI for inspecting the project's vertical-slice ticket DAG, complexity metrics, critical path, active Git worktrees, and live Smart Zone execution telemetry.

---

## Launch

1. Check that `.agents/scripts/dashboard.mjs` exists in the repository. If it has not been copied yet, fall back to this skill's co-located `./scripts/dashboard.mjs` (or run `/aw-init-agents` / `/aw-update-agents` to sync it into `.agents/scripts/`).
2. Start the server in the background (or a dedicated terminal tab), forwarding any user-supplied `--port` or `--host` argument:
   ```bash
   node ./.agents/scripts/dashboard.mjs --port 4321
   ```
   *(If `.agents/scripts/dashboard.mjs` is not present yet, run `node <skill-dir>/scripts/dashboard.mjs --port 4321`.)*
   - Default URL: `http://127.0.0.1:4321`
   - Environment overrides: `DASHBOARD_PORT`, `DASHBOARD_HOST`
   - One-shot JSON snapshot (for scripting or smoke checks):
     ```bash
     node ./.agents/scripts/dashboard.mjs --once
     ```
3. Share the local URL (`http://127.0.0.1:<port>`) with the user so they can open it in their browser.

---

## What It Displays (Strictly Read-Only)

- **Ticket DAG & Waves:** Reads `.agents/tickets/*.md`, computes topological waves (`blocked_by`), detects cycles safely, and highlights the longest dependency chain (**Critical Path**).
- **Complexity Metrics:** Calculates progress %, critical path depth, max parallelism, active worktree count, AFK/HITL split, and an overall complexity score (`Low` / `Medium` / `High`).
- **Active Worktrees:** Maps `git worktree list --porcelain` and `.worktrees/wt-<id>` to their ticket nodes.
- **Live Telemetry & Smart Zone:** Polls `/api/state` every 2 seconds and renders `.agents/runtime/<ticket-id>.json` (current phase, attempt counter, context token bar against `smartZoneLimitTokens`, last message, and log tail).
