# Connect without the NAS or a GPU

Run these commands from the unzipped folder. Python 3.10+ and its standard library are enough for the server and metadata checks. The demo movies are already included. The optional generator needs FFmpeg with libx264 and AAC, and ffprobe.

```sh
python3 fixtures/check_library.py
python3 mock/server.py --check
python3 mock/server.py
```

The last command stays up on `http://127.0.0.1:8791` until Ctrl+C. Use `--port 8891` if occupied. Point a local backend at it. If loopback binding is unavailable, read the files directly. The harness binds only to the same host, has no authentication and never contacts a real service. Use host processes for this test. Inside a container, loopback would refer to that container.

## Two separate HTTP test libraries

1. **Scale and organization** — GET `/archive` returns the 77-row, metadata-only collection under `sessions`. CSV numbers are strings, some sizes are rounded. The original filenames, actual dates and directory locations have been replaced. See [the catalog notes](fixtures/LIBRARY.md). Do not try to play these fictitious paths. Import twice. Confirm 77 sessions, 120 file references and three cautions, with no duplicate highlights.
2. **Real playback, fictional footage** — GET `/demo/manifest` returns four short sessions with five files. Prefix each asset path with `/media/`. The server supports one HTTP byte range per request. Local files are under `fixtures/generated/`. Use the 32-second recordings to test seeks, editing and building comparisons. Run 4 is intentionally damaged. Its declared ending is a trap for an importer that trusts container metadata alone.

```sh
curl -s http://127.0.0.1:8791/demo/manifest
curl -s -D - -H 'Range: bytes=0-31' http://127.0.0.1:8791/media/source/run-2.mp4 -o /dev/null
curl -s -X POST http://127.0.0.1:8791/demo/analyse -d '{"session_id":"ridge-02"}'
```

## Analysis and failures

POST `/demo/analyse` accepts a synthetic session ID. It returns event candidates, a simulated detector name and an incomplete flag. Captions, time spans and event types come from [the answer key](fixtures/demo/labels.json). This exercises integration without inference. Score a real detector with that file withheld from its input. Never train, score or rank by reading the expected search answers.

POST `/demo` with these JSON objects individually. GET the same route to check the switch settings. Restart resets everything.

| Body | Expected result for the client |
|---|---|
| `{"online":false}` | Reads return 503. Keep the existing index and edits intact. Mark playback temporarily unavailable. |
| `{"online":true,"worker":"busy"}` | Media works again. Analysis returns 429 with Retry-After. Persist one deferred job. |
| `{"worker":"failed"}` | Analysis returns 503. Manual curation, search of indexed content and playback remain available. |
| `{"worker":"ok"}` | Resume a pending analysis once and keep previously approved changes. |

The HTTP interface is a test contract. A mounted folder adapter can read real video files directly. The real worker may use a queue or a separate host. Keep provider-specific schemes outside the domain model. Never connect the sample endpoints to real jobs.

## Verifiable demo

- Read [the mini-library guide](fixtures/demo/README.md) for a 45-second edit, three aligned comparison frames and five retrieval questions. Optional rebuild in a *fresh* directory from the ZIP root with `python3 fixtures/demo/make_demo.py --out regenerated`. The shipped directory is already populated.
- A hit on the red enemy must lead to the relevant scene of session 2, starting at second 9. Return no unsupported fishing story. Show a result once even if two renditions exist. Reject the missing ending of session 4.
- Test data deliberately lacks dialogue. No local model is required for the first demonstration. Show which results used prewritten labels, real audio/video analysis, manual tags or model inference.

## Browse the current NAS structure offline

The owner clarified that the NAS collection is larger and more varied than the historical batch. The [two-share fixture](fixtures/mixed-smb/README.md) is the primary example for library browsing. Point two local filesystem providers at `fixtures/mixed-smb/shares/Recordings` and `fixtures/mixed-smb/shares/Recordings-Archive`. No SMB daemon or credentials are needed. The two HTTP mock scopes above remain independent.

```sh
python3 fixtures/mixed-smb/materialize.py
python3 fixtures/mixed-smb/materialize.py --probe
```

The optional probe uses FFmpeg, ffprobe and pdftotext. A term from the second page of the notes, “copper lantern at the east lookout”, should produce a page-2 result. Check images and the loose MKV as well. If a repository omits empty directories, recreate the tree in a fresh directory using the fixture guide. Test a single missing year by temporarily disabling that dataset in an in-memory adapter, without deleting anything.

For irregular historical folder matching, [the blind scan](fixtures/structure/README.md) supplies an alternate view of the existing 77 sessions with ambiguous and conflicting evidence. Evaluate the importer without loading the answer key.

## Demo data for size and trouble

The stack's demo library is chosen with `RUNBACK_DEMO_LIBRARY` in `.env`, one per stack and database. The default, `mixed-smb`, stays small. `large` is for long lists: about 60 made-up games and 5,000 files of about a kilobyte each, over `Recordings` (2021 to 2025) and `Recordings-Archive` (2015 to 2020), generated at the first start in a few seconds and never committed. It has a folder with 900 recordings of one game, one with 600 of many, mixed folders, long names and other scripts, byte-identical copies, pictures, PDFs and other files. The videos are still colours with three frames: their length and size in pixels are real, their content is nothing. The first check of them takes about a minute; checking all the videos then keeps the worker busy for about a quarter of an hour.

The demo writes only into its own volume. A new library is built only on a new demo volume, which gets a file from the image; an empty folder of your own is refused. The marker then carries the number of this installation, which is also kept in a small volume of its own (`demo-state`). The commands below refuse in real mode, without that marker and number, on a folder that is not on the disk of the demo's volumes, and on any link, network share or other mount in it. A demo stack made before this keeps working, but refuses these commands: remove it with its volumes and start again. The library must be named in `.env`, also for these commands. In a worktree, run them from its folder with `docker compose -p runback-wt-<name> -f compose.yaml -f compose.dev.yaml -f compose.worktree.yaml` in place of `docker compose`.

**A history** of watching, bookmarks, notes, answers, corrections and undo, made through the same functions as the app. Run it once the first check is done and all videos are checked (it refuses until then); a second run adds nothing.

```sh
docker compose exec api python -m runback.demo.history
```

**A year in trouble.** Only the `demo-library` service may write to the demo volume. The app notices at its next check.

```sh
docker compose run --rm demo-library python -m runback.demo.states away      # or refused, emptied, swapped, replaced
docker compose run --rm demo-library python -m runback.demo.states restore
docker compose exec api python -m runback.demo.states stop-check             # starts a check and stops it halfway
```

| State | What happens to the year |
|---|---|
| `away` | Its folder is gone |
| `refused` | Runback may not open it |
| `emptied` | The folder is there and empty |
| `swapped` | It holds a few other files, as with another disk |
| `replaced` | Every file has its name and other bytes |

`--year Recordings-Archive/2018` chooses the year; without it, the newest year of `Recordings` that has files. One year at a time: `restore` first. A command that was interrupted is undone by the next run. `restore` checks every file of the year against the list it made before, overwrites nothing that the demo did not make, and deletes nothing that it cannot put back.
