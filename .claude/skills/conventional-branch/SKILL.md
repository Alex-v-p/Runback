---
name: conventional-branch
description: 'Create or name git branches in this repo following the Conventional Branch spec (feature/, fix/, refactor/, chore/, release/, hotfix/), always branching from dev in its own worktree. Use when creating a new branch, starting new work, naming a branch, or checking whether a branch name is valid.'
allowed-tools: Bash
---

# Conventional Branch

Adapted from [github/awesome-copilot `skills/conventional-branch`](https://github.com/github/awesome-copilot/tree/main/skills/conventional-branch) (MIT), tailored to this repo. Spec: <https://conventional-branch.github.io>.

## Branch model

| Branch                 | Role                                                                            |
| ---------------------- | ------------------------------------------------------------------------------- |
| `main`                 | Release branch. Only updated via PR from `dev`. Never commit directly here.     |
| `dev`                  | Integration branch. Only updated via PR. Never commit directly here.            |
| `<type>/<description>` | Short-lived work branches, **created from `dev` and merged back through a PR**. |

If the base branch changes, switch it here, in `create-pr`, `git-commit`, `scripts/wt.mjs` and the guard hook together.

## Name format

`<type>/<description>`

| Type        | Purpose                                       |
| ----------- | --------------------------------------------- |
| `feature/`  | New features or enhancements                  |
| `fix/`      | Bug fixes                                     |
| `refactor/` | Restructuring code without changing behaviour |
| `chore/`    | Docs, config, tooling, dependencies           |
| `release/`  | Release prep, e.g. `release/v1.1.0`           |
| `hotfix/`   | Urgent production fix (ask the user first)    |

Rules: lowercase `a-z`, `0-9`, `-` (dots only in `release/` versions); kebab-case, 2–5 words, ~50 characters; no spaces, underscores, `--`, `..`, or leading/trailing `-`/`.`; include an issue number when there is one (`feature/issue-12-saved-searches`).

| ✅ Valid                        | ❌ Invalid (why)                    |
| ------------------------------- | ----------------------------------- |
| `feature/seek-previews`      | `Feature/Search` (uppercase)        |
| `fix/capture-date-timezone`  | `fix/date_format` (underscore)      |
| `chore/claude-code-setup`       | `feature/new--page` (double hyphen) |
| `refactor/split-library-routes` | `stuff/my-work` (unknown type)      |

## Workflow

1. **Determine type and description** from the task; ask only if genuinely unclear. Default to `feature/`.
2. **Validate and normalize** the name (lowercase, spaces/underscores → `-`, collapse `--`, strip edge `-`).
3. **Create it in its own worktree from a fresh `origin/dev`** (never switch the main checkout):

   ```bash
   npm run wt:new -- <short-name> --branch <type>/<description>
   ```

   Add `--up` to start that worktree's own Compose stack (own database and ports).
4. **Report** the branch name, worktree path and ports. Pushing your own work branch (`git push -u origin <branch>`) is fine; never push `main` or `dev`.

When the work is done, it goes back into `dev` via a draft PR (`create-pr` skill), and the worktree is removed with `npm run wt:rm -- <short-name>`.
