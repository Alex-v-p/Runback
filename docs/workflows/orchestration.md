# Orchestration (web app sessions and long runs)

How a long run works: a session in the Claude Code web app, or a local session Alex asks to orchestrate. The SessionStart hook (`.claude/hooks/session-mode.mjs`) loads this file into web app sessions; local sessions get [`quick-changes.md`](quick-changes.md). The shared rules in the root `CLAUDE.md` (boundaries, containers, checks, done means, git) apply to both.

The main session plans and orchestrates; agents in `.claude/agents/` do the focused work.

## Per feature

1. **Plan** (plan mode, since this is multi-slice work). Ask open questions up front in one round, then run without check-ins. The handover under `docs/handover/` says what to build; the architecture and development docs say how.
2. **Split** into slices with disjoint files, usually along feature ownership. Shared pieces (the OpenAPI file and generated web client, shared models, migrations, compose files, lockfiles, `CHANGELOG.md`, shared UI components) change first and serially, or are owned by one named slice.
3. **Fan out** with the `parallel-slices` skill (or the user-level `/parallel-work` for Workflow runs): one `implementer` per slice, each in its own `npm run wt:new` worktree with its own Compose project, database and ports. Run 6–8 agents at once, in waves; more only when Alex asks.
4. **Review per slice** as soon as it reports (`reviewer`), one fix round by the same implementer, recheck by the same reviewer, then merge the slice branch into the feature branch and run `npm run check:changed -- --base HEAD~1`, so a break traces to one slice.
5. **UX pass** after larger UI merges: one `ux-evaluator` per affected screen, in parallel, at 375 and 1280 px. Then a `smoke-checker` uses the feature as a non-technical user would and reports pass/fail (the "Done means" check; don't open the browser in the orchestrator).
6. **Ship**: `drift-checker` on the branch, push it once and open the PR into `dev` as a draft (`create-pr`). CI runs the full matrix on every push; fix failures with `gh pr checks` / `gh run view <id> --log-failed` (or Auto-fix). Never merge.
7. **Clean up**: `npm run wt:rm -- <name> --delete-branch` for every worktree you created (stops its Compose project, removes its volumes and the worktree, deletes the branch once merged). Confirm nothing you started is still running.

## Keeping the orchestrator cheap

Most usage in a long run is the orchestrator re-reading its own context, so keep it small:

- **No hands-on work**: no source reads, Bash checks or browser use in the orchestrator. Delegate them to an agent that returns a few lines (`Explore`, `test-runner`, `smoke-checker`).
- **One report per agent**: every brief ends with "Report once, when done, in at most 10 lines: status, branch and commit, checks and result, open points, Not verified. No progress messages, logs or file contents."
- **No polling**: don't check usage, git or agent progress in a loop; you are notified when an agent finishes.
- **Model per agent**: every Agent call and Workflow `agent()` names an agent type above or an explicit model. General-purpose and Workflow agents default to Sonnet; Opus only for planning, review, evaluation and the failed-twice escalation.
- **Run state in a file**: keep `RUN-STATE.md` (`<!-- delete-before-merge -->`) on the feature branch, or under `.agents/<run>/` when it must stay local, with the plan, each slice's status and branch, decisions, open points and everything created (worktrees, Compose projects, ports). Update it after each wave.
- **Rotate**: past ~500k context, or after each milestone, update `RUN-STATE.md` and hand off to a fresh session that starts by reading it.

## Rules for the run

- No agent runs the full verification matrix locally (unless Alex asks); `npm run check:changed` with the slice's base only. PostgreSQL-backed tests only where the slice changes persistence (`--postgres`, disposable project).
- **Docker is shared.** Every worktree and check uses its own Compose project; never stop, reuse or remove the developer's stack or another agent's containers and volumes.
- **Drafts and pushes.** CI runs on every push to a PR, drafts included: batch pushes (one per finished wave or fix round). Never run `gh pr ready` yourself.
- Use `test-runner` for check runs, `Explore` for searches and `smoke-checker` for browser checks; small edits (docs, config, one-liners) can be done directly.
- Models are the repo-configured ones per agent type. Escalate by model, not effort: an implementer that fails its checks twice is re-dispatched with `model: "claude-opus-5-6"`.
- Substantive behaviour, contract, migration, data-safety or job-reliability changes always get an independent `reviewer`; a self-review is not one.
- **Status**: one line per milestone or wave; a push notification (PushNotification tool) when done or blocked on Alex.
- The final report ends with **"Not verified:"** and confirms the cleanup.
