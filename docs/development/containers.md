# Containers

Builds, dependency installs and locks, generators, migrations and the running app all use Docker. Git, editing and search run on the host.

- `compose.yaml` is the production-like stack; `compose.dev.yaml` adds live reload.
- `./scripts/up-dev` starts the dev stack of the main checkout. `npm run wt:up -- <name>` starts a worktree's own stack, with project `runback-wt-<name>`, its own volumes and its own ports (`46x0` web, `86x0` API).
- Names the scripts rely on: services `web` (port 8080), `api` (port 8000), `worker` and `postgres` (user and database `runback`, `POSTGRES_PASSWORD`); a `development` build target in `apps/web/Dockerfile` and `services/backend/Dockerfile`; placeholder values in `.env.example` that are enough to start the demo.
- Docker is shared with other projects. Never stop or remove containers, volumes or projects you did not start.
