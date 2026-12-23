---
name: git-commit
description: 'Create git commits in this repo using its Conventional Commits format (docs/development/commits.md). Use whenever committing changes, writing a commit message, or when the user says "commit" or "/git-commit". Analyzes the diff, stages logically grouped files, picks type and scope, and commits. Never commits to main or dev.'
allowed-tools: Bash
---

# Git Commit

The format is owned by [`docs/development/commits.md`](../../../docs/development/commits.md): read it if you haven't this session. This skill adds the repo's safety rules and the workflow.

## Repo rules (non-negotiable)

- **Never commit directly to `main` or `dev`.** They only change through a PR. Work happens on a branch created from `dev` (see the `conventional-branch` skill). The guard hook blocks it anyway.
- **Commit only when the user (or your brief) asks.** Pushing your own work branch is fine (see "Git" in `CLAUDE.md`); never push `main` or `dev`.
- **Never** change git config, skip hooks (`--no-verify`), force-push, or amend/rewrite already-pushed commits.
- **Never commit secrets or private data**: `.env`, credentials, tokens, real recordings or screenshots, NAS addresses, database dumps, exports. Tests and fixtures use synthetic data only. If such a file is staged, stop and warn the user.
- Respect `.gitignore`; never force-add (`.agents/` planning files and local worktree files stay out).

## Message format (summary of commits.md)

```
type(scope): short description

[optional body: why, consequences, migration steps; wrapped at 72 chars]

Co-Authored-By: <the trailer given by the harness>
```

- Imperative, lowercase start, no trailing period, about 72 characters or fewer.
- Several related changes in one commit: separate them with commas after one prefix (`feat(library): add year filter, keep position on return`).
- A feature or fix includes its tests and docs in the same commit.
- Breaking public change: `!` after type/scope plus a `BREAKING CHANGE:` footer with migration guidance.
- End with the attribution trailer from the current system instructions.

### Scopes

| Scope       | Area                                                        |
| ----------- | ----------------------------------------------------------- |
| `web`       | `apps/web` when the change is not one feature               |
| `backend`   | `services/backend` when the change is not one feature       |
| `worker`    | Media worker and job handling                               |
| `db`        | `services/backend/migrations`                               |
| `infra`     | Compose files, `infra/` (reverse proxy), `scripts/` |
| `ci`        | `.github/`                                                  |
| `claude`    | `CLAUDE.md`, `.claude/` (agents, skills, hooks, settings), `docs/workflows/` |
| feature names | e.g. `library`, `search`, `moments`, `recaps`, `exports`, `compare`, `ai`, `activity`, `auth` when a change is one feature across layers |

Omit the scope for truly repo-wide changes (`docs: clarify local setup`). Propose a new scope to the user rather than inventing one silently.

## Workflow

1. **Check where you are**: `git branch --show-current` and `git status --porcelain`. On `main` or `dev`: stop and offer a work branch.
2. **Analyze the diff**: `git diff --staged` (or `git diff`), and `git log --oneline -10` to match the existing style.
3. **Stage deliberately**: specific paths (`git add path/to/file`), never blindly `git add -A`. One coherent change per commit; split unrelated changes and tell the user. Re-check `git diff --staged`.
4. **Commit** with a heredoc so multi-line messages survive:

   ```bash
   git commit -m "$(cat <<'MSG'
   feat(library): add saved searches

   Co-Authored-By: <attribution trailer>
   MSG
   )"
   ```

5. **Verify and report**: `git log --oneline -3`, `git status -sb`. Report the hash and header and whether the branch is ahead of its remote.

If a git hook fails: fix the underlying issue and create a **new** commit; don't bypass the hook.
