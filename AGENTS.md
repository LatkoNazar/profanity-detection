# profanity-detection — Agent Engineering Guidelines

> **Smart Zone:** Keep the user-facing context focused on goals, decisions, ticket status, and evidence. Workers read implementation files and logs in their own sessions.

## User-facing Orchestrator

- **Mandatory Entry Route:** Every non-trivial task MUST start by routing through `.agents/skills/orchestrate-work/SKILL.md` (reinforced by `hook-prompt-route.sh`). Use the selected procedure's file when the chat client reserves the slash command for explicit invocation.
- Answer questions, clarify acceptance criteria, choose the next step, and own the current project brief.
- Never run raw `git worktree add` — always use `./.agents/scripts/worktree-up.sh <ticket-id>` (enforced by `hook-pre-bash.sh`).
- Delegate repository investigation, code and test edits, verification, review, and integration to the appropriate worker. Keep the user-facing session free of implementation edits.
- Always pass `.agents/agents/<role>.md` and relevant `.agents/rules/*.md` when delegating to workers, brief them with the goal, acceptance criteria, relevant paths, and the worktree or commit to inspect, and log each handoff with `./.agents/scripts/runtime-state.sh`. Ask for a concise verdict, artifact references, and the next action.
- If delegation is unavailable, report the blocker and preserve the brief for the next session.

## 1. Architecture: Vertical Slices & Deep Modules

- **Vertical Slices Only (Tracer Bullets):** Every ticket and commit must deliver a complete, testable vertical path (`DB/State -> Deep Module Facade -> Contract -> UI/Client -> Test`). Never implement horizontal layers in isolation.
- **Deep Modules:** Domain logic lives inside vertical modules (`modules`, `approaches`, `shared`).
  - Each module exposes **one narrow public interface** (`facade.py`).
  - Everything else lives inside `internal/`.
  - **Strict Boundary Rule:** Never import from another module's `internal/*` directory. Always go through its public facade.
- **Testing at the Seam:** Write integration tests against the module's public facade using the sandboxed database/services. Never mock internal classes or repositories; only mock external third-party I/O adapters.
- **Ticket-First Rule:** Before any source code edit, an active `status: in-progress` ticket must exist in `.agents/tickets/` (deterministically enforced by `.agents/scripts/hook-pre-edit.sh`).
- **No Prose Comments in Code:** Do not add prose comments to source code, tests, or scripts. Express intent with names, types, or tests and record durable rationale in project documentation. Preserve required license headers and tool or runtime directives. Remove stale comments in changed code after preserving any still-valid constraints.

## 2. Workflow & Skills (Pull Model)

Config lives in `.agents/workflow.json`. Domain vocabulary lives in `GLOSSARY.md`.
- Interactive skills: `/aw-grill-me`, `/aw-to-spec`, `/aw-to-tickets`, `/aw-implement`, `/aw-dashboard`, `/aw-update-agents`, `/aw-antislop`, `/aw-handoff`, `/lint-comments`.
- Autonomous rules (`.agents/rules/`): `codebase-design`, `tdd`, `ddd`, `code-review`, `sync-contracts`, `code-simplification`.

1. **Alignment (`/aw-grill-me`):** Relentless decision-tree interview before writing any spec or code.
2. **Specification (`/aw-to-spec`):** Synthesize decisions into a PRD under `.agents/specs` (or configured tracker).
3. **Vertical Slicing (`/aw-to-tickets`):** Break the PRD into tracer-bullet tickets with `blocked_by` edges and `afk` / `hitl` tags in `.agents/tickets`.
4. **Implementation (`/aw-implement <ticket-id>`):**
   - Spins up an isolated Git worktree (`./.agents/scripts/worktree-up.sh <id>`).
   - **Implementer** executes strict Red-Green-Refactor (`.agents/rules/tdd.md`) using fast `./.agents/scripts/verify.sh --affected`.
   - **Tester** selects and runs the blast-radius test suite in a fresh context window, absorbing raw logs.
   - **Reviewer** checks the diff in a fresh context window (`.agents/rules/code-review.md`) with pushed project standards.
   - **Merger** merges the branch, runs `./.agents/scripts/verify.sh --full`, and removes the worktree (`./.agents/scripts/worktree-down.sh <id>`).
5. **Interactive Checkpoints & Context Hygiene (`/aw-handoff` & `clear > compact`):** Confirm the interview outcome, PRD, ticket plan, and verified delivery with the user. Offer to proceed, revise, or revisit an earlier decision and wait at each checkpoint. Carry forward saved artifacts, never use `/compact`, and use `/aw-handoff` or `/clear` when the user-facing context approaches 80k tokens.

Use `/lint-comments` to provision or repair the project's parser-backed comment checks. Run the checks through `verify.sh` once configured.

## 3. Key Commands

- **Fast check (affected modules only):** `./.agents/scripts/verify.sh --affected`
- **Full vertical verification loop:** `./.agents/scripts/verify.sh --full`
- **Create worktree:** `./.agents/scripts/worktree-up.sh <ticket-id>`
- **Destroy worktree:** `./.agents/scripts/worktree-down.sh <ticket-id>`
- **Run autonomous AFK loop:** `./.agents/scripts/afk-loop.sh`
Read PROJECT.md for scope. Use only Codex roles and sequential review. Keep audio and training artifacts outside Git. Use Python and local tests without Docker or frontend services.

## ML experiments

- Each runnable model owns its implementation and architecture README under `approaches/<name>/`. Keep alternative training settings for the same model in MLflow.
- Put reusable audio, tracking and training utilities in `shared/`. Keep model-specific logic inside the relevant approach.
- Compare models on identical validation examples. Never promote a comparison run to the training champion or mix a new validation set into an existing series.
