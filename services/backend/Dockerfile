# syntax=docker/dockerfile:1
# Build context: the repository root.
#   docker build --target development -f services/backend/Dockerfile .
# The API, the worker, the migrations and the demo library builder all run this image with
# a different command. Without --target you get the production image.

FROM ghcr.io/astral-sh/uv:0.14.0 AS uv

# ---------------------------------------------------------------- shared runtime

FROM python:3.13.18-slim-trixie AS base

RUN apt-get update \
  && apt-get install --yes --no-install-recommends ffmpeg poppler-utils tesseract-ocr tesseract-ocr-eng \
  && rm -rf /var/lib/apt/lists/*

# The virtual environment lives outside the source tree, so a bind mount cannot hide it.
ENV PATH=/opt/venv/bin:$PATH \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONUNBUFFERED=1 \
  UV_LINK_MODE=copy \
  UV_PROJECT_ENVIRONMENT=/opt/venv \
  UV_PYTHON_DOWNLOADS=never \
  RUNBACK_DEMO_FIXTURES_DIR=/workspace/docs/handover/fixtures

# An empty named volume takes over the owner of the folder it is mounted on.
RUN useradd --uid 1000 --user-group --no-create-home --home-dir /tmp runback \
  && mkdir -p /sources /data/derived /data/cache /data/scratch /data/exports /data/saved /data/demo-state /workspace/services/backend \
  # A new, empty demo volume takes this over; a mounted folder hides it (runback.demo.proof).
  && touch /sources/.runback-demo-volume \
  && chown -R runback:runback /sources /data /workspace

WORKDIR /workspace/services/backend

# ---------------------------------------------------------------- development: tools, tests, all fixtures

FROM base AS development

COPY --from=uv /uv /usr/local/bin/uv
COPY services/backend/pyproject.toml services/backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-install-project

COPY --chown=runback:runback docs/handover /workspace/docs/handover
COPY --chown=runback:runback services/backend ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen

ENV MYPY_CACHE_DIR=/tmp/mypy-cache \
  RUFF_CACHE_DIR=/tmp/ruff-cache

USER runback
EXPOSE 8000
# No access log: it shows query strings. The app logs requests itself.
CMD ["uvicorn", "--factory", "runback.api.app:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--reload", "--reload-dir", "src"]

# ---------------------------------------------------------------- production dependencies

FROM base AS production-environment

COPY --from=uv /uv /usr/local/bin/uv
COPY services/backend/pyproject.toml services/backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project

COPY services/backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

# ---------------------------------------------------------------- demo manifest without answers

FROM base AS demo-manifest

COPY docs/handover/fixtures/mixed-smb/manifest.json /tmp/full-manifest.json

# materialize.py needs the paths, sizes and checksums. The rest includes expected search answers.
RUN python - <<'SCRIPT'
import json
from pathlib import Path

full = json.loads(Path("/tmp/full-manifest.json").read_text(encoding="utf-8"))
files = [{key: item[key] for key in ("path", "bytes", "sha256")} for item in full["files"]]
reduced = {"format": full["format"], "directories": full["directories"], "files": files}

Path("/tmp/manifest.json").write_text(json.dumps(reduced, indent=2) + "\n", encoding="utf-8")
SCRIPT

# ---------------------------------------------------------------- production

FROM base AS production

# Only what the demo library is built from. Never copy the whole fixtures folder: the answer keys
# (structure/expected.json, demo/labels.json, generated/manifest.json) stay out of this image.
COPY docs/handover/fixtures/mixed-smb/materialize.py /workspace/docs/handover/fixtures/mixed-smb/
COPY --from=demo-manifest /tmp/manifest.json /workspace/docs/handover/fixtures/mixed-smb/
COPY docs/handover/fixtures/mixed-smb/shares /workspace/docs/handover/fixtures/mixed-smb/shares
COPY docs/handover/fixtures/generated/source /workspace/docs/handover/fixtures/generated/source
COPY docs/handover/fixtures/generated/derived /workspace/docs/handover/fixtures/generated/derived

COPY services/backend/alembic.ini ./
COPY services/backend/migrations ./migrations
COPY --from=production-environment /opt/venv /opt/venv

USER runback
EXPOSE 8000
# No access log: it shows query strings. The app logs requests itself.
# Forwarded headers are trusted from anyone who reaches this port: that is the web container, which
# overwrites them, and this computer. See "Client address" in docs/architecture/overview.md.
CMD ["uvicorn", "--factory", "runback.api.app:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--forwarded-allow-ips", "*"]
