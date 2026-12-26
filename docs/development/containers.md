# Containers

Builds, dependency installs and locks, generators, migrations and the running app all use Docker. Git, editing and search run on the host.

- `compose.yaml` is the production-like stack (`./scripts/up`); `compose.dev.yaml` adds live reload, and `compose.real.yaml` replaces the demo library with real recordings.
- `./scripts/up-dev` starts the dev stack of the main checkout, after `cp .env.example .env`. `npm run wt:up -- <name>` starts a worktree's own stack, with project `runback-wt-<name>`, its own volumes and its own ports (`52x0` web, `92x0` API; the main checkout uses 5200 and 9200).
- Open a worktree's app as `http://<name>.localhost:<web port>`, not as `localhost`: browsers share cookies between the ports of one host, so stacks on the same host name would sign each other out.
- Names the scripts rely on: services `web` (port 8080), `api` (port 8000), `worker` and `postgres` (user and database `runback`, `POSTGRES_PASSWORD`); a `development` build target in `apps/web/Dockerfile` and `services/backend/Dockerfile`; placeholder values in `.env.example` that are enough to start the demo.
- Docker is shared with other projects. Never stop or remove containers, volumes or projects you did not start.

## The stack

- `migrate` (`alembic upgrade head`) and `demo-library` (`python -m runback.demo`) run once and exit. The API and the worker wait for both.
- `demo-library` is the only service that can write to the demo volume; it does nothing when `RUNBACK_MODE` is `real`. The API and the worker see `/sources` read-only. For real recordings, set `RUNBACK_SOURCES_PATH`: `up`, `up-dev` and `wt:up` then add `compose.real.yaml`, which mounts that folder instead. It must exist, because Docker would otherwise create it, possibly on the NAS. With `RUNBACK_MODE=real`, `up` and `up-dev` stop before Docker when the line is empty or the folder is not there. Never add `:z` or `:Z` to that mount: it relabels the originals.
- The API and the worker refuse to start when `RUNBACK_MODE` does not match what is mounted: a demo needs the marker of the demo builder, a real library needs `compose.real.yaml`.
- With real recordings, they also refuse to start when any mount at or below `/sources` accepts writes. `compose.real.yaml` asks for a recursive read-only mount, which needs Docker Engine 25 and Linux 5.12 or later; an older engine refuses to start.
- A year folder that is mounted on the host after the start only becomes visible in the containers after a restart of the stack. Until then its files count as offline, not as deleted.
- A stack holds one demo library and one mode. Both are stamped in the database at the first start, and the app refuses to start with another one. To change either, use another stack, or remove this one with all its volumes.
- Volumes: `postgres`, `demo-library`, `derived`, `cache`, `scratch`, `exports` and `saved`. A backup needs `postgres` and `saved`.
- Logs never hold a query string, because it contains the owner's search words: Uvicorn's access log is off, the API logs its own requests, nginx logs the path only, and `apps/web/proxy.conf.mjs` removes the query from the errors of the development proxy.
- Containers in `compose.yaml` run without root, with a read-only file system and a memory limit. Ports are bound to this computer.

## Live reload

Code in `services/backend/src`, `apps/web/src` and `apps/web/public` is mounted and reloads by itself. After any other change, such as a dependency, a Dockerfile, an Angular setting or a new migration, start the stack again.

## Generators and locks

- API contract and web client: `npm run api:generate` in the repository root builds both development images and writes `services/backend/openapi/` and `apps/web/src/app/core/api/generated/`.
- Python lock, after editing `pyproject.toml`: `docker run --rm --user "$(id -u):$(id -g)" -e UV_CACHE_DIR=/tmp/uv -v "$PWD/services/backend:/work" -w /work ghcr.io/astral-sh/uv:0.14.0-python3.13-trixie-slim uv lock`
- Web lock, after editing `package.json`: `docker run --rm --user "$(id -u):$(id -g)" -e npm_config_cache=/tmp/npm -v "$PWD/apps/web:/work" -w /work node:24.24-bookworm-slim npm install --package-lock-only`
