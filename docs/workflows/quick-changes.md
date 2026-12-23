# Quick changes (local sessions)

How a chat on Alex's own machine (desktop app, VS Code extension or CLI) works. The SessionStart hook (`.claude/hooks/session-mode.mjs`) loads this file into every local session; web app sessions, and local sessions asked to orchestrate, use [`orchestration.md`](orchestration.md). The shared rules in the root `CLAUDE.md` apply to both.

A local chat is for simple, actionable results, fast. No plan mode for small fixes and UI tweaks: say what you'll do in 2–3 lines and start.

## The loop

1. **Find.** Grep/Glob for the files; read only the part you need (the doc map in `CLAUDE.md` says which doc).
2. **Branch.** Never edit the main checkout: `npm run wt:new -- <name> --branch <type/name>` gives a worktree from fresh `origin/dev` with a `.env` from `.env.example`, its own Compose project (own database) and its own ports. Add `--up` to start its dev stack.
3. **Edit** only the files of this task.
4. **Check.** `npm run check:changed` only. Fix what fails in your files; report failures elsewhere. No full matrix locally unless Alex asks: CI runs it on the PR.
5. **See it.** For anything user-facing, open the worktree's app (`http://<name>.localhost:<web port>` from `npm run wt:list`) in the browser pane and use it as a user would, with synthetic data.
6. **Ship** when asked to commit or open a PR: commit, push the work branch and open the PR into `dev` as a draft (`create-pr`). Fix CI failures from `gh run view <id> --log-failed`. Never merge.
7. **Report.** A few lines: what changed, where (clickable paths), and **"Not verified:"**. Then `npm run wt:rm -- <name>` once the work is pushed or merged.

**Pushes.** CI runs the full matrix on every push to a PR, drafts included: batch pushes (one per finished chunk or fix round, not per commit). Never run `gh pr ready` yourself.

## Recipes

| Change                         | Read (minimum)                                                  | Too big for a quick chat when                                             |
| ------------------------------ | --------------------------------------------------------------- | ------------------------------------------------------------------------- |
| **UI tweak** (spacing, a state) | The matching section of `docs/handover/PRODUCT.md`              | it needs a new screen, a new shared component or a navigation change |
| **Copy**                       | The screen's neighbours, for consistent wording                 | the wording is a product decision: ask                                    |
| **Bug fix**                    | The failing file, its callers and its tests                     | the cause spans the API and the worker or needs a migration                     |
| **API or data access**         | `docs/architecture/overview.md` and the feature's package       | it needs a migration or a contract change     |
| **Docs or config**             | The doc map in `CLAUDE.md` for where the doc lives              | it renames or moves files that other docs point to: suggest `drift-checker` |

## Handing over

When a task is too big (more than about five files, a migration, a contract change, a new screen, a whole feature), say so in one line and offer a handover prompt for an orchestrating session (or orchestrate here if Alex says so):

```
Goal: <one sentence>
Area: <the handover section and acceptance criteria>
Where: <the files and references found so far>
Constraints: <rules that matter>
Open points: <questions Alex still has to answer>
Done when: <the acceptance check>
```
