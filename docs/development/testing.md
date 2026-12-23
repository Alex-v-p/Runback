# Testing

- While working: `npm run check:changed` (`-- --base <sha>` for a slice, `--postgres` when persistence changed, `--build` for the web production build). The script's header explains which tests it selects.
- CI runs everything on each push to a pull request into `dev` or `main`.
- Tests that need PostgreSQL carry the `postgres` marker and read `RUNBACK_TEST_DATABASE_URL`.
- Name backend tests after the module or feature they cover (`test_library_scan.py`), so the script finds them.
- Fixtures: the bundled data in `docs/handover/`. Git drops empty folders, so recreate the share tree with `python3 docs/handover/fixtures/mixed-smb/materialize.py --out <new folder>`. The three fixture libraries are separate; never add their counts together.
- Answer keys score results. Detection and grouping code must never read them.
