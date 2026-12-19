---
name: orchestrate-work
description: "Route plain-language project questions, feature ideas, and ticket execution to the appropriate agent workflow."
argument-hint: "[question, feature, or ticket]"
---

# Orchestrate Work

Keep the user-facing session focused on the request, decisions, and results. Delegate code edits, tests, review, and integration to workers. Pass paths and commit IDs between roles. Bring concise verdicts and evidence references back to the conversation.

| User intent | Route |
| --- | --- |
| Ask about the project, code, or status | Answer from known state or ask Explorer for a read-only investigation. |
| Discuss a feature or change with unresolved product or architecture decisions | Follow the `aw-grill-me` interview in the current chat. Use known facts to narrow the questions. |
| Turn an agreed design into a specification | Follow `aw-to-spec` when the request includes producing the spec. |
| Turn an existing specification into tickets | Follow `aw-to-tickets` when the request includes decomposition. |
| Implement a ready ticket | Follow `aw-implement` with the resolved ticket ID. If a clear implementation request has no ticket yet, establish acceptance criteria and prepare the ticket before starting the cycle. |
| Run the ready queue or run unattended | Use the `aw-implement` queue or terminal route only when the user requested that scope. |
| Set up, run, or repair comment checks | Follow `lint-comments` and delegate any implementation changes. |

Load the chosen procedure from the installed skill, typically `.agents/skills/<name>/SKILL.md`. If the chat client does not expose explicit-only skills to the model, follow the readable procedure file directly. If the file is unavailable, surface the missing skill and its slash command.

## Interactive checkpoints

Show the result, useful artifact links, open questions, and one recommended next step. Ask one clear question and wait for the user's answer before crossing a checkpoint, including when they originally asked for the full workflow. A reply such as “так” approves the proposed transition when it is clear what the user is answering. When the user requests changes, revise the current stage or return to the relevant earlier stage, then present the updated result for confirmation. Continue in the same chat using the saved artifacts.

| Checkpoint | What to ask |
| --- | --- |
| After `aw-grill-me` | Are the decisions complete from your side? Draft the PRD, reopen a decision, or run another focused round? |
| After `aw-to-spec` | Does the PRD capture the agreed scope and acceptance criteria? Approve it and draft tickets, revise it, or revisit a requirement? |
| After `aw-to-tickets` drafts the DAG | Does the ticket breakdown and dependency order work? Approve publication, adjust a slice, or revisit the spec? If the user also approves starting a specific ticket at this checkpoint, carry that decision forward. Otherwise confirm which ticket to start after publishing. |
| After implementation and verification | Does the verified result meet expectations? Proceed with the configured PR or merge step, request a revision, or inspect evidence first? |

An explicit command can enter at the stage it names. Stop at that stage's next interactive checkpoint. An explicitly requested unattended run uses its AFK procedure.
