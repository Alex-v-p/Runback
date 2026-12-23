# Data model

One PostgreSQL schema, created by Alembic revision `0001`. Each table's columns are in the `models.py` of its package under `services/backend/src/runback/`; this page gives the overview and the rules that the columns alone do not show.

| Package | Tables | Holds |
| --- | --- | --- |
| `core` | `app_setting` | Settings and the `library_mode` stamp |
| `auth` | `owner`, `auth_session`, `login_attempt` | The single account, signed-in browsers (token hashes only), login attempts |
| `activity` | `activity_event` | What changed, when and by whom |
| `jobs` | `job`, `job_attempt`, `job_checkpoint` | Background work, each try, and finished parts |
| `sources` | `source`, `dataset`, `entry`, `scan_run`, `scan_error` | Physical location: roots, year folders, files and folders, scans |
| `sources` | `content`, `content_match`, `entry_content` | Content identity: which bytes, possible matches that wait for a decision, and which entry held them when |
| `media` | `media_probe`, `readable_range`, `derived_asset` | Facts about a video, and the files made from it |
| `documents` | `image_info`, `document_info`, `document_page` | Facts about images and PDFs, and searchable page text |
| `games` | `game`, `game_alias`, `game_rule`, `game_assignment`, `playthrough`, `recording`, `rendition`, `copy_candidate`, `companion_link` | Library meaning |
| `moments` | `moment` | Positions and intervals in a recording |
| `library` | `bookmark`, `playback_position`, `opened_item`, `note`, `saved_search`, `browse_state` | What the owner makes while browsing |

## Conventions

- Ids are UUIDv7, times are `timestamptz` in UTC (except `recording.recorded_local`), positions are integer milliseconds and intervals are half-open.
- Enums are `text` with a CHECK. The allowed values are a `Literal` in the owning `models.py`.
- Every foreign key has an index, and none cascades: removing something is always an explicit step.
- Defaults are set by the models, not by the database.
- A change to the schema is a new revision. `tests/migrations` fails when the models and the migrations differ.

## Location and availability

- `source.root_path` is relative to `RUNBACK_SOURCES_ROOT`. `entry.relative_path` is relative to its source, also for entries in a year dataset. `entry.path_bytes` is only set for a name that is not valid UTF-8.
- Each source has a dataset with path `''` for loose items. Each year folder is its own dataset, so one can be offline alone.
- "Offline" is never written to an entry. Readers derive availability from the health of the source and dataset plus `entry.presence`.
- `dataset.identity` holds the file system facts of the last confirmed scan (device, file system type, top-level names). It only hints that another disk is mounted at that path; comparing the known entries decides. Until then the dataset is `unverified`, and a scan that stops for the owner is `needs_confirmation`.
- A path is unique among `present` entries only: a missing entry keeps its last path as history.
- Only a complete scan of a verified dataset may set `presence` to `missing`. A scan never deletes an entry.
- A move is the same content at a new path while the old path goes missing in a complete scan. The entry keeps its id and gets the new path, and the move is recorded in the activity history. When duplicates make it ambiguous, it is not a move.
- `entry.hidden_at` and `source.removed_at` are owner decisions that can be undone. They keep every owner edit and never touch a file.

## Content and meaning

- `content` is one row per distinct file content. Exact duplicates, proven by a `full` fingerprint, share it and keep their own entries. Files that only share a `sampled` fingerprint get a row each and a `content_match`.
- Everything the owner makes hangs on `content`, `recording` or `entry`, never on a path.
- A `recording` is one logical session of play. Every video content gets one with a single `rendition`, until a pair of copies is confirmed. PDFs and images never get one.
- `recording.recorded_local` is the local date and time as written in the evidence, without a time zone. It is never converted to UTC. `recorded_precision` says how much of it is known.
- A `moment` is stored once and reused by bookmarks, search and recaps. Its positions are on the timeline of its `content_id`. A moment has at most one live `bookmark`.
- `game_rule` holds owner corrections only; a folder rule points at the directory's entry. A NULL `game_id` there means "not a game, or unknown". `game_assignment` is the result: it can be recomputed at any time, and rules always win.

## History and jobs

- `activity_event` is append-only: a trigger rejects UPDATE and DELETE. A correction is a new event that refers to the old one.
- An event is written in the same transaction as the change. A repeated `idempotency_key` adds nothing.
- At most one job per `kind` and `dedupe_key` is queued, running or paused (partial unique index).
- A worker owns a job only while the row carries its `lease_token`. Every commit of a handler checks this, so a worker that lost its lease cannot save late results.

## Demo and real

The first start stamps `library_mode` in `app_setting`. The API and the worker refuse to start when `RUNBACK_MODE` differs, so demo and real data never share a database.
