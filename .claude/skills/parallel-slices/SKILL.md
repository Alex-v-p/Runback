---
name: parallel-slices
description: "Run several implementer agents at the same time, each in its own git worktree (npm run wt:new) with its own Compose project and database, with a reviewer per slice, then merge their results into the current feature branch, check the blast radius, open the draft PR and clean up. Use when the user asks to build several things in parallel, or says '/parallel-slices'."
---

# Parallel slices

The pattern for larger work (`docs/workflows/orchestration.md`): one implementer per slice in its own worktree, its own reviewer, merged one slice at a time. Run 6–8 agents at once for most features, in waves. (The user-level `/parallel-work` skill is the Workflow-tool variant of the same pattern.)

## 1. Plan the slices

Before launching, know for every slice:

- **What** it builds: the handover section or design spec, and acceptance criteria.
- **Boundaries:** the paths it may change, disjoint from every other slice. Slices usually follow features: `apps/web/src/app/features/<feature>` or `services/backend/src/runback/<feature>`. Shared pieces are built first and serially, or owned by exactly one slice: the OpenAPI file and generated web client, migrations (one head), shared models and settings, `compose*.yaml`, lockfiles, `CHANGELOG.md`, shared UI components and styles. When slices need the same contract or helper, the plan names the slice that builds it; the others use its contract.
- **Base:** the feature branch has everything committed (worktrees start from a commit); note its sha.

In an attended run, ask open questions up front in one round, with a concrete split as the recommended option. Unattended, choose the split yourself and log it under "Open questions" (see "Unattended runs" in `CLAUDE.md`). Never invent scope beyond the docs.

## 2. Create the worktrees

One per slice, from the main session, before launching:

```bash
npm run wt:new -- <slice-name> --base <feature branch> --branch <type>/<slice-name>
```

Each gets a `.env` from `.env.example`, its own Compose project (`runback-wt-<slice-name>`: own Postgres and derived-file volumes) and its own port slot (printed in the summary, stored in `.worktree.json`). Add `--up` only for a slice that needs the running app. Keep a list of every worktree, Compose project and port you create.

## 3. Launch

Launch all slices in **one message**: one `Agent` call per slice with `subagent_type: "implementer"` and `run_in_background: true`. The brief:

```
Work only in: <worktree path> (branch <slice branch>, base <base sha>).
Build: <handover section or design spec>, acceptance criteria <...>.
You may change only: <paths>
You may read and call, but not change: <paths>
Shared pieces: <which slice builds what; use its contract>
App (only if needed): npm run wt:up -- <slice-name> → http://<slice-name>.localhost:<web port> (own database).
Check: npm run check:changed -- --base <base sha> only. No full matrix.
Then commit on your branch.
Report once, when done, in at most 10 lines: status (done / blocked / failed), branch and commit, checks and result, open points, Not verified. No progress messages, logs or file contents.
```

Tell the user what's running in one line (skip in an unattended run).

## 4. Review per slice

As soon as a slice reports (don't wait for the others), launch a `reviewer` on its branch: the brief, the diff range (`<base sha>...<slice branch>`) and the implementer's report. Blockers and majors go back to the **same** implementer for one fix round, and the same reviewer rechecks. An implementer that fails its checks twice is re-dispatched with `model: "claude-opus-5-6"`.

## 5. Merge and ship

1. Merge each reviewed slice into the feature branch, one at a time: `git merge --no-ff <slice branch>`, then `npm run check:changed -- --base HEAD~1`. Fix a break before the next merge.
2. Apply what the agents listed as "Needed outside my scope", then rerun the check.
3. After larger UI merges: one `ux-evaluator` per affected destination, in parallel. Then a `smoke-checker` does the "Done means" browser check against the feature branch's worktree stack and reports pass/fail.
4. `drift-checker` on the branch, then push it once and open the PR into `dev` as a draft (`create-pr`). CI runs the full matrix; fix failures from `gh pr checks` / `gh run view <id> --log-failed`. Never merge the PR.

## 6. Clean up (required)

For every worktree you created: `npm run wt:rm -- <slice-name> --delete-branch --into <feature branch>`. It stops that worktree's Compose project and removes its volumes, removes the worktree, and deletes the branch only when it is merged. Then check that `git worktree list`, `docker compose ls` and `docker ps` show nothing of yours. Never touch the developer's own stack or another run's projects.

## 7. Report

What each slice built, reviewer verdicts and fixes, what you merged, check results, the PR link, the cleanup confirmation, and **"Not verified:"**. Unattended: what you logged under "Open questions".
