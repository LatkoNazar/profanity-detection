---
name: lint-comments
description: "Set up, run, or fix deterministic comment lint for the project's actual languages and comment policy. Use when initializing comment lint, tightening comment rules, checking a patch, or troubleshooting a comment lint failure."
argument-hint: "[setup | --affected | --module <name> | --full]"
---

# Source Comment Lint

Use the comment policy from the project's `AGENTS.md` and `/antislop`. The default rejects new prose comments in source, tests, and scripts. Preserve required license headers and tool or runtime directives. Generic lint suppressions remain subject to the project policy. Put durable rationale in design documentation and express behavior in names, types, and tests.

## Run

From the target repository root, run the executable project adapter:

```bash
./.agents/scripts/lint-comments.sh --affected
./.agents/scripts/lint-comments.sh --module <name>
./.agents/scripts/lint-comments.sh --full
```

Use `--affected` when invoked without a scope. If the adapter is missing, report that lint is unconfigured. Set it up when the user requests setup or when `/init-agents` delegates it. The verification template runs the adapter whenever it is installed, forwarding the scope and `BASE_REF`. The contracts-only command does not run comment lint.

## Set up

1. Inspect tracked source paths, file extensions, manifests and existing lint configuration. Include first-party tests and scripts. Reuse existing paths and ignore rules for generated or vendor code. Report coverage gaps explicitly.
2. Reuse the project's existing parser or linter to get comment tokens with positions. For JavaScript and TypeScript, an ESLint custom rule can inspect `context.sourceCode.getAllComments()` with the project's configured parser. Python can use `tokenize.COMMENT`. Go can use `go/parser` with `parser.ParseComments`. Use a parser that supports the project's actual dialect and verify embedded language coverage where applicable. [ESLint custom rules](https://eslint.org/docs/latest/extend/custom-rules), [Python tokenize](https://docs.python.org/3/library/tokenize.html), [Go parser](https://pkg.go.dev/go/parser).
3. Exempt required headers and directives by exact content and position using the parser's tokens. A prose search can help classify comment tokens after parsing. Use the parser to distinguish comments from text in strings, URLs, heredocs and regex literals. Treat docstrings, documentation nodes and compatibility-sensitive comments according to the language semantics and project policy.
4. Install an executable `.agents/scripts/lint-comments.sh` using the project's pinned tools. Have it emit `path:line:column` with a short reason and return nonzero for violations or check errors. Keep it read-only. Expose the same command in CI when the project has a CI verification gate.
5. For an existing customized `verify.sh`, add the adapter call to the ordinary verification modes. Forward the scope and `BASE_REF`, propagate the adapter's exit status, and retain the existing verification steps.

## Scope and baseline

- `--affected` checks added or modified comment tokens in the branch and local worktree changes. Use the merge base between `BASE_REF` (project default branch if unset or empty) and `HEAD`, compare to the current worktree, and include unignored new source files. Preserve path boundaries for spaces and other special characters. For multiline tokens, check the entire token when any part intersects an added or changed line. Preserve rename baseline where available.
- `--module <name>` applies affected checks to the requested module using the project's module paths. Reject unknown names.
- `--full` runs every configured language check. Preserve the project's accepted legacy baseline so existing comments do not block unrelated work. For CI or a post-integration checkout, supply a reference to the pre-change commit or use the project's tracked lint baseline. Fail clearly if a required reference cannot be resolved.
- Keep exceptions narrow and visible in lint configuration. Old comments in code touched by the change remain a review concern. Transfer valid constraints before removing stale prose.

## Verify setup

Prove that the adapter rejects a new prose comment and an edited multiline comment. Confirm it accepts comment markers inside literals, required directives, and untouched legacy comments. Check each configured language with representative syntax. Run the adapter through `verify.sh` to prove the failure blocks the workflow.
