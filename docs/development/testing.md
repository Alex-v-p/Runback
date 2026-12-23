# Testing

- While working: `npm run check:changed` (`-- --base <sha>` for a slice, `--postgres` when persistence changed, `--build` for the web production build). The script's header explains which tests it selects.
- CI runs everything on each push to a pull request, whatever its base branch, and on `dev` and `main`. It uses the same `development` images.
- `./scripts/test-production` builds the production images and starts them as a stack of its own (ports 5295 and 9295). It covers what development images cannot show, such as the nginx configuration, the files in the image and a worker that keeps running. CI runs it; run it yourself after changing a Dockerfile, `compose.yaml` or nginx.
- `check:changed` takes the lock file in `RUNBACK_BUILD_LOCK`, when set, around each image build, so parallel runs build one at a time.
- Tests that need PostgreSQL use a database fixture, which adds the `postgres` marker by itself, and read `RUNBACK_TEST_DATABASE_URL`. Without that variable they fail; they are never skipped silently. `services/backend/tests/conftest.py` explains which fixture to use.
- A route that may answer without a session needs a line in `PUBLIC_ROUTES` in `tests/api/test_api_security.py`.
- Name backend tests after the module or feature they cover (`tests/library/test_library_scan.py`), so the script finds them.
- Fixtures: the bundled data in `docs/handover/`. Git drops empty folders, so recreate the share tree with `python3 docs/handover/fixtures/mixed-smb/materialize.py --out <new folder>`. The three fixture libraries are separate; never add their counts together.
- Answer keys score results. Detection and grouping code must never read them.
