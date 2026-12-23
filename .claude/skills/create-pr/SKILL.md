---
name: create-pr
description: 'Open a pull request for the current branch in this repo. Use when the user asks to create, open or prepare a PR / pull request, or says "/create-pr". Pushes the branch, writes a Conventional Commits title and an English description (Summary + Changes), and opens a draft PR into dev with the GitHub CLI.'
allowed-tools: Bash
---

# Create PR

## Repo rules (non-negotiable)

- **Base branch is `dev`.** `main` only takes PRs from `dev`.
- **Never open a PR from `main` or `dev` itself.** Work branches come from the `conventional-branch` skill.
- Agents may push their own work branch and open its PR into `dev` without asking each time. Never force-push. Never merge (the guard hook asks Alex).
- Open it as a **draft** (`--draft`). Only Alex marks a PR ready: never run `gh pr ready`.
- CI (`.github/workflows/ci.yml`) runs the full matrix on every push to a PR into `dev` or `main`, drafts included, so push rarely: once when opening the draft, then once per finished chunk or fix round.
- Fix CI failures yourself from `gh pr checks <number>` and `gh run view <run-id> --log-failed` (or let Auto-fix handle them): fix everything visible in the failed run, check locally with `npm run check:changed`, then push once. Never ask Alex to paste logs.
- **Never** read, print or use stored git credentials or tokens directly.

## PR format

**Title**: same format as commits (`docs/development/commits.md`): `type(scope): description`, imperative, no period, ≤ 72 chars. It describes the PR as a whole.

**Description**, in English:

```markdown
## Summary

<2–3 sentences: what changes and why.>

## Changes

- **<area>**: <change>
- **<area>**: <change>

## Not verified

- <what wasn't checked locally, or "nothing">

🤖 Generated with [Claude Code](https://claude.com/claude-code)
```

- Group the bullets by area (the commit scopes). Keep them about the outcome, not a file list.
- Mention migration or stored-data consequences and `CHANGELOG.md` updates explicitly.
- Keep the attribution line from the harness at the end (use the current one).

## Workflow

1. **Check the branch**

   ```bash
   git branch --show-current
   git status --porcelain
   git fetch origin dev
   git log --oneline origin/dev..HEAD
   git grep -l -e '^<!-- delete-before-merge -->'
   ```

   - On `main` or `dev`: stop and offer a work branch.
   - Uncommitted changes: ask whether to commit them first (via `git-commit`) or leave them out.
   - No commits ahead of `origin/dev`: stop, nothing to open.
   - The grep lists files: they are temporary work docs that must be deleted before merging. Tell the user which, and ask whether they can go now.

2. **Read what changed**: `git log --format='%s%n%b' origin/dev..HEAD` and `git diff --stat origin/dev...HEAD`. Write the title and body; save the body to a file in the scratchpad.

3. **Check, push and open**

   ```bash
   npm run check:changed
   git push -u origin <branch>
   gh pr create --draft --base dev --head <branch> --title "<title>" --body-file <body-file>
   ```

4. **Report** the title and the PR link. Merging is Alex's call.
