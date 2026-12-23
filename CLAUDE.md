# CLAUDE.md

## What we're building

Runback is Alex's private, self-hosted video explorer: browse, search and relive long gameplay recordings that stay where they are on the NAS, then reuse the moments in recaps and exports. Stack: Angular 21 and Tailwind CSS 4 (`apps/web`, npm), one Python package with a FastAPI API and a media worker (`services/backend`, uv, PostgreSQL, Alembic, FFmpeg), run with Docker Compose.

## Doc map

Start at [the context map](docs/README.md); read the relevant doc **section**, not every doc. Each requirement has one owning document: link to it, don't copy it.

| Need                                | Document                                                                                   |
| ----------------------------------- | ------------------------------------------------------------------------------------------ |
| How a session or a long run works   | `docs/workflows/quick-changes.md`, `docs/workflows/orchestration.md` (see "Session modes") |
| Priorities and boundaries           | `docs/handover/OWNER.md`                                                                   |
| What to build, acceptance cases     | `docs/handover/PRODUCT.md`, `docs/handover/PLATFORM.md`                                    |
| NAS structure, media, integrations  | `docs/handover/ARCHIVE.md`, `docs/handover/ENGINEERING.md`                                 |
| Offline fixtures and mock server    | `docs/handover/MOCK.md` and the fixture READMEs                                            |
| Code placement, processes, contracts | `docs/architecture/overview.md`                                                           |
| Originals, secrets, AI, history     | `docs/architecture/data-safety.md`                                                         |
| Build, run, checks, CI              | `docs/development/containers.md`, `docs/development/testing.md`                            |
| Commit messages                     | `docs/development/commits.md`                                                              |
| Local task plans (gitignored)       | `.agents/`, `.claude/crew/`                                                                |

## Boundaries

- Keep work within the user's scope and preserve unrelated changes.
- **Original recordings are read-only.** No code path writes, renames, moves or deletes under a source root. Derived files, caches and exports have their own stores.
- **A missing mount is not a deletion.** Offline, denied, incomplete and deleted are different states; owner edits survive all of them.
- **The library works without AI.** AI is optional, local only, never a hidden cloud fallback. Suggestions, accepted results and owner edits stay distinct.
- **Answer keys stay out of inference.** `fixtures/structure/expected.json` and the answers in `fixtures/demo/labels.json` are for scoring and for the fake provider, never for real detection or grouping code.
- Business behaviour lives in its feature package. No giant handlers, universal workers, forced layers or unrelated refactors.
- Update the owning doc when behaviour or boundaries change. No decision log.
- Keep `CHANGELOG.md` (Unreleased) for user-visible changes, and test upgrades of existing data when a migration changes it.
- **The repo is public.** Synthetic data only. No secrets, real recordings or screenshots, NAS addresses, mount paths, dumps or exports in Git, images or logs.
- When code relies on an open question, mark it `ASSUMPTION(<id>): <what we assumed>`.

## Containers

- Builds, dev servers, dependency installs/locks, generators and migrations run in Docker containers (`docs/development/containers.md`). Tests may run on the host with isolated dependencies; the app and infrastructure they target run in containers. Git, editing, search and doc checks run on the host.
- The full dev stack: `./scripts/up-dev` (main checkout) or `npm run wt:up -- <name>` (a worktree's own stack).
- **Docker is shared.** Use a unique Compose project per worktree or test run (`wt.mjs` and `check-changed.mjs` do this). Never stop, reuse or remove the developer's own stack, containers or volumes, or another agent's.

## Checks

- **While working: only `npm run check:changed`** (from the repo or worktree root). It builds the CI tooling images for the touched areas and runs the scoped checks in containers: Prettier, the API-client drift check and the touched tests for `apps/web`; Ruff, mypy, the matching non-PostgreSQL pytest files, a single Alembic head and the OpenAPI drift check for `services/backend`; Compose validation; the hook and script tests. A slice passes against its base: `npm run check:changed -- --base <sha>`. Add `--postgres` when persistence changed, `--build` for the web production build.
- **No full matrix locally** (`npm run check` + `npm test` for all of web, the full pytest suite) unless Alex asks. CI (`.github/workflows/ci.yml`) runs everything on every push to a PR into `dev` or `main`, drafts included, so push rarely.
- **Generated files**: the web API client (`apps/web/src/app/core/api/generated/`), the committed OpenAPI file (`services/backend/openapi/`) and lockfiles are generated; the guard hook blocks hand edits. Regenerate with `services/backend/scripts/generate_openapi.py` and `npm run api:generate`, in containers.
- Report actual commands and results, and the checks you did not run. Never claim a tool works that you didn't run.

## Done means

- Before saying a feature is done, use it in the browser (the worktree's stack, browser pane) as a non-technical user would, with the demo library. In an orchestrated run a `smoke-checker` agent does this and reports pass/fail.
- Every hand-off ends with an explicit **"Not verified:"** list.

## Human readability

- Write code for a reviewer seeing the file for the first time: clear control flow and descriptive names over compact expressions or abbreviations.
- Separate imports, declarations, state, computed views, lifecycle setup and methods with blank lines. Inside methods, separate distinct steps with a blank line, not every statement.
- Keep HTML elements and Angular control-flow blocks visually distinct: nested content on its own indented lines, blank lines between meaningful sections, no chained closing/opening tags or isolated angle brackets. Follow the configured formatter (Prettier for `apps/web`, Ruff for Python).
- One declaration per statement. Name nontrivial data shapes; extract a small helper when it makes a dense expression readable. No layers or abstractions just to shorten a file.
- Short comments for non-obvious assumptions, invariants, units, ordering or workarounds: say why, don't repeat the code.
- Keep reusable UI styles and theme tokens easy to find with section labels; keep large fixture data visibly separate from logic.
- Don't hand-format generated files, lockfiles or vendor code. Check formatting changes for altered text spacing, Angular bindings and responsive layouts.

## Working

- **Plan mode** only for multi-slice work (features, refactors, anything spanning several slices). Small fixes and UI tweaks: a 2–3 line summary, then straight to work.
- **Parallelism**: run 6–8 agents at once for most features (more when Alex asks), split by file ownership: one writer per file, including the OpenAPI file, generated clients, lockfiles, migrations, tests and docs. Before two agents work in related areas, the plan names which one builds the shared piece; the others use its contract.
- **Review**: substantive behaviour, contract, migration, data-safety or job-reliability changes get an independent `reviewer`. Small obvious edits don't need a team.
- **Worktrees**: never work in the main checkout. Create each with `npm run wt:new -- <name> [--branch <type/name>] [--up]` (fresh `origin/dev`, `.env` from `.env.example`, own Compose project, database and port slot). Remove it with `npm run wt:rm -- <name> [--delete-branch]` when done. When you hand Alex a URL, say which branch, commit and Compose project it runs against.
- **Status**: long runs post a one-line status at each milestone or wave, and send a push notification (PushNotification tool) when done or blocked on Alex.

## Unattended runs

Alex starts unattended runs in bypass/auto permission mode. Agents never edit `.claude/settings*.json` permissions (the guard hook asks Alex) and never touch the guard's secret rules: `.env` stays unreadable in every run. When Alex says the run is unattended:

- **No questions.** Pick the proposed default (or the safest reasonable one) and log each choice under "Open questions" in a doc Alex names (or a `<!-- delete-before-merge -->` notes file on the branch), with the alternative.
- Commit, push your own work branches and open draft PRs into `dev` freely. **Never merge a PR.**

## Session modes

The SessionStart hook (`.claude/hooks/session-mode.mjs`) loads the workflow and names the mode; if there is no "Session mode:" line in your context, read the file yourself.

- **Local** (desktop app, VS Code, CLI): [`docs/workflows/quick-changes.md`](docs/workflows/quick-changes.md).
- **Web app** (`CLAUDE_CODE_REMOTE=true`), or a local session asked to orchestrate: [`docs/workflows/orchestration.md`](docs/workflows/orchestration.md).

Subagents follow their own definition in `.claude/agents/` plus this file.

## Agents, skills, hooks and scripts

- **Agents** (`.claude/agents/`): `Explore` (Haiku, search), `implementer` (Sonnet, one slice), `reviewer` (Opus, read-only review), `test-runner` (Haiku, checks), `drift-checker` (Haiku, Markdown-only doc fixes), `ux-evaluator` (Opus, rendered UI), `smoke-checker` (Sonnet, done check in the browser). An implementer that fails its checks twice is re-run with `model: "claude-opus-5-6"`.
- **Skills** (`.claude/skills/`): `git-commit`, `conventional-branch`, `create-pr`, `parallel-slices`. User-level `simple-ux` (what goes on a screen) and `polished-ui` (how it looks) for UI work; the approved design wins where they differ.
- **Hooks** (`.claude/hooks/`): `session-mode`, `guard` (blocks `.env` access and environment dumps, forced adds, commits to `main`/`dev`, skipped git hooks, pushes to `main`/`dev`, force-pushes and hand edits to generated files; asks before PR merges, `gh pr ready`, workflow runs and permission-settings edits), `format` (Prettier for `apps/web`, Ruff via `uvx` for Python, when available), `docs-only` (drift-checker's edit limit). Tests: `node --test .claude/hooks/guard.test.mjs`.
- **Scripts**: `scripts/wt.mjs` (`npm run wt:new|wt:rm|wt:list|wt:up|wt:down`), `scripts/check-changed.mjs` (`npm run check:changed`). The root `package.json` only holds these scripts; the web app's dependencies live in `apps/web`.

## Git

- Use the `git-commit`, `conventional-branch` and `create-pr` skills. Commit format: `type(scope): short description` (`docs/development/commits.md`). Work branches come from `dev`.
- You may push your own work branches and open **draft** PRs into `dev` without asking. Never push to `main` or `dev`, never force-push, never merge PRs, never `gh pr ready`. "Merge into dev" always means via a PR; `main` takes PRs from `dev`.
- Temporary work docs start with `<!-- delete-before-merge -->` and are deleted before the branch merges.
