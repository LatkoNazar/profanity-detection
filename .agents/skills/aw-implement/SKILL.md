---
name: aw-implement
description: "Implement ticket(s) in isolated Git worktree with Docker dev sandbox, TDD & code review."
argument-hint: "<ticket-id> | --all"
disable-model-invocation: true
---

# Implement Ticket(s) in Worktree Sandbox (`/aw-implement`)

Execute one ticket (`/aw-implement <ticket-id>`) or run the unblocked AFK ticket DAG (`/aw-implement --all`) using isolated Git worktrees and cloned Docker dev sandboxes.

Supports **two execution engines** automatically:
1. **Native Sub-Agents (In-Chat Orchestration):** Uses your current AI environment's native sub-agent tool (Claude Code `Task`, Antigravity `invoke_subagent` / `swarm`, Codex/Cursor sub-agents) so every step (`Implementer`, `Reviewer`, `Merger`) runs in a fresh <100k token Smart Zone context window.
2. **Headless CLI Loop:** Delegates to `./.agents/scripts/afk-loop.sh` when requested for unattended terminal runs.

---

## Process for Native Sub-Agent Execution

The user-facing session owns the brief, task state, and decisions. Delegate implementation edits, test execution, code review, and integration. If no worker can run, report the blocker and retain the brief.

On each handoff, pass the ticket and acceptance criteria, worktree path, base and candidate commit IDs, and any prior findings the worker needs. Ask workers to return the commit they acted on, a verdict, evidence paths, and any blocking findings. Keep raw logs and full diffs in the worktree. Tester and Reviewer results apply to the candidate commit they inspected. If the candidate changes, send it through both gates again.

> **Optional Live Telemetry:** On each sub-agent handoff in chat runs, call `FROM_AGENT=<role> TO_AGENT=<next> DURATION_SEC=<sec> VERDICT=<verdict> ./.agents/scripts/runtime-state.sh <ticket-id> <phase> <attempt> <context_tokens> "<summary>"` (e.g., `VERDICT=STARTED|HANDOFF|PASSED|FAILED|APPROVED|CHANGES_REQUESTED|MERGED`) to update `.agents/runtime/<ticket-id>.json` and `.events.jsonl` so `/aw-dashboard`'s live `Stream` and `Graph` tabs populate in real time with per-agent Smart Zone status and retry loops.

### Step 1: Resolve Target Ticket(s)
- Read `.agents/workflow.json` and check `.agents/tickets/` (or configured Kanban tracker).
- If the user passed a `<ticket-id>`, verify its `blocked_by` dependencies are `done`.
- If the user explicitly requested the queue or passed `--all`, find all unblocked tickets marked `status: ready-for-agent` (up to `maxParallelWorktrees`).
- If no argument was provided, use the ready ticket already identified in the conversation. If there is no clear target, ask for the ticket ID.

### Step 2: Spin Up Isolated Worktree + Cloned Docker Dev Sandbox
For each active `<ticket-id>`, run:
```bash
./.agents/scripts/worktree-up.sh <ticket-id>
```
This creates `.worktrees/wt-<ticket-id>` on branch `feat/<ticket-id>`, clones the live dev databases (Postgres, MongoDB, Redis), Docker volumes, and local profile/upload folders into sandbox `wt_<ticket-id>`, and writes `.env` with isolated ports.

### Step 3: Spawn Implementer Sub-Agent (Fresh Context)
Dispatch a fresh sub-agent rooted at `.worktrees/wt-<ticket-id>` with the instructions from `.agents/agents/implementer.md` and the last 5 commits (`git log -n 5 --oneline`):
- Build the complete **Vertical Slice** (`DB -> Deep Module Facade -> Contract Sync -> Frontend Feature -> Test`).
- Follow `.agents/rules/tdd.md` (Red -> Green against the public facade using the cloned sandbox DB).
- Run fast `./.agents/scripts/verify.sh --affected` during coding iterations so only modified vertical modules are tested.
- Commit all changes to `feat/<ticket-id>` using Conventional Commit subjects with `Ticket:` / `Verified:` / `LAYERS_TOUCHED:` trailers.
- Include `LAYERS_TOUCHED: <comma-separated subset of: backend, ui, contracts, db, security, infra>` in the final handoff response so downstream conditional evaluators route cleanly regardless of stack.

### Step 4: Deterministic Verify-Gate & Parallel Evaluation Fan-Out (Fresh Contexts)
Run the deterministic gate (`./.agents/scripts/verify.sh --affected`) inside `.worktrees/wt-<ticket-id>`. If it fails, send the failure tail back to a fresh Implementer sub-agent immediately.

Once the deterministic gate passes, launch **all applicable read-only evaluators in parallel**, each in its own fresh context window:
1. **Smart Tester (`tester`) — always:** Follow `.agents/agents/tester.md`. Inspect `git diff main...HEAD`, select and run the appropriate verification tier (`--affected` + neighboring module callers + E2E smoke tests + Geometry/Text-Range Diagnostic Radar if public facades/UI changed), save local UI verification screenshots (`1440x900`, `1024x768`, `390x844`) into `.agents/evidence/<ticket-id>/`, keep raw logs in the worktree, and return `TEST_VERDICT: PASSED` or `TEST_VERDICT: FAILED` with a short root-cause diagnosis.
2. **Independent Reviewer (`reviewer`) — always:** Follow `.agents/agents/reviewer.md` and `.agents/rules/code-review.md`. Inspect `git diff main...HEAD` across both axes (Spec & Doubt + Deep Modules & Architecture) and return `REVIEW_DECISION: APPROVED` or `REVIEW_DECISION: CHANGES_REQUESTED` with concise, actionable fixes.
3. **UI Polisher (`ui-polisher`) — conditional:** Launch in parallel when `orchestration.roles.uiPolisher.enabled` is not `false`, `LAYERS_TOUCHED` includes `ui` or `frontend` (falling back to a `git diff` UI file extension check only if `LAYERS_TOUCHED` was omitted), and `.agents/agents/ui-polisher.md` exists. Follow `.agents/agents/ui-polisher.md` to inspect 3-viewport zoomed crops with `.agents/scripts/ui-ref.py` and return `POLISH_VERDICT: APPROVED` or `POLISH_VERDICT: POLISH_REQUIRED` with a region-by-region defect list.

### Step 5: Fan-In Aggregation & Single-Pass Retry
Wait for all launched parallel evaluators to complete:
- If **all** launched evaluators pass (`TEST_VERDICT: PASSED`, `REVIEW_DECISION: APPROVED`, and if launched `POLISH_VERDICT: APPROVED`), proceed straight to Step 6 (`merger`).
- If **one or more** evaluators fail, concatenate **all** failing outputs into a single structured feedback block (`=== TESTER FEEDBACK ===`, `=== UI POLISHER FEEDBACK ===`, `=== REVIEWER FEEDBACK ===`) and dispatch **one** fresh Implementer retry pass (up to `maxReviewIterations`). Every modified candidate commit re-enters the deterministic gate and parallel evaluation fan-out.

### Step 6: Confirm Delivery & Spawn Merger Sub-Agent
Once all parallel evaluators pass, share the verified commit, acceptance results, and evidence. In the interactive flow, ask whether to proceed with the configured PR or merge step, revise the result, or inspect the evidence. Wait for the user to approve the verified commit. If they request a change, return to the Implementer and repeat the verification and delivery checkpoint for the new commit.

After approval:
- Merge `feat/<ticket-id>` into the base branch (or open a PR if `mergeStrategy == "pr"`).
- Run `./.agents/scripts/verify.sh --full` on the base branch to verify full integration.
- Mark the ticket as `done` in `.agents/tickets/<ticket-id>.md` (or tracker).
- Tear down the worktree and purge all cloned Docker databases/containers/volumes:
```bash
./.agents/scripts/worktree-down.sh <ticket-id> true
```
