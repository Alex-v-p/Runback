# Data model

One PostgreSQL schema, created by the Alembic revisions from `0001` on. Each table's columns are in the `models.py` of its package under `services/backend/src/runback/`; this page gives the overview and the rules that the columns alone do not show.

| Package | Tables | Holds |
| --- | --- | --- |
| `core` | `app_setting` | Settings and the `library_mode` and `demo_library` stamps |
| `auth` | `owner`, `auth_session`, `known_device`, `login_attempt` | The single account, signed-in browsers and browsers that signed in before (token hashes only), login attempts per purpose |
| `activity` | `activity_event` | What changed, when and by whom |
| `jobs` | `job`, `job_attempt`, `job_checkpoint`, `periodic_slot` | Background work, each try, finished parts, and the last time slot in which each periodic job was started |
| `sources` | `source`, `dataset`, `entry`, `scan_run`, `scan_error` | Physical location: roots, year folders, files and folders, scans |
| `sources` | `content`, `content_match`, `entry_content` | Content identity: which bytes, possible matches that wait for a decision, and which entry held them when |
| `media` | `media_probe`, `readable_range`, `derived_asset`, `saved_frame` | Facts about a video, the files made from it, and single pictures the owner saved |
| `documents` | `image_info`, `document_info`, `document_page`, `text_recognition`, `document_reading` | Facts about images and PDFs, searchable page text, how far text recognition got per page, and reading that is busy or ended without a result |
| `games` | `game`, `game_alias`, `game_rule`, `game_assignment`, `playthrough`, `recording`, `rendition`, `copy_candidate`, `companion_link`, `dismissed_suggestion` | Library meaning |
| `moments` | `moment` | Positions and intervals in a recording |
| `library` | `bookmark`, `playback_position`, `opened_item`, `note`, `saved_search`, `browse_state` | What the owner makes while browsing |

## Conventions

- Ids are UUIDv7, times are `timestamptz` in UTC (except `recording.recorded_local` and `image_info.taken_local`), positions are integer milliseconds and intervals are half-open.
- Enums are `text` with a CHECK. The allowed values are a `Literal` in the owning `models.py`.
- Every foreign key has an index, and none cascades: removing something is always an explicit step.
- Defaults are set by the models, not by the database.
- A change to the schema is a new revision. `tests/migrations` fails when the models and the migrations differ.

## Location and availability

- `source.root_path` is relative to `RUNBACK_SOURCES_ROOT`. `entry.relative_path` is relative to its source, also for entries in a year dataset. When any part of a path is not valid UTF-8, `relative_path` and `name` hold an escaped form and `entry.path_bytes` the exact bytes of the whole path. `core.paths.storable_path` makes both, so that different paths never get the same text.
- Each source has a dataset with path `''` for loose items. Each year folder is its own dataset, so one can be offline alone.
- "Offline" is never written to an entry. Readers derive availability from the health of the source and dataset plus `entry.presence`.
- `dataset.identity` holds the file system facts of the last confirmed scan (device, file system type, top-level names). It only hints that another disk is mounted at that path; comparing the known entries decides. Until then the dataset is `unverified`, and a scan that stops for the owner is `needs_confirmation`.
- A path is unique among `present` entries only: a missing entry keeps its last path as history.
- Only a complete scan of a verified dataset may set `presence` to `missing`. A scan never deletes an entry.
- A move is the same content at a new path while the old path goes missing in a complete scan. The entry keeps its id and gets the new path, and the move is recorded in the activity history. When duplicates make it ambiguous, it is not a move.
- The root folder of a source is an entry too: path `''`, depth 0, no parent.
- `entry.joined_into_id` marks a second record of a file or folder that turned out to be a known one. The known entry took over its path and the owner's work. The second record stays as history, is always `missing`, and no list shows it.
- `entry.hidden_at` and `source.removed_at` are owner decisions that can be undone. They keep every owner edit and never touch a file.

## Content and meaning

- `content` is one row per distinct file content. Exact duplicates, proven by a `full` fingerprint, share it and keep their own entries. Files that only share a `sampled` fingerprint get a row each and a `content_match`. For a possible move, `content_match.entry_id` is the file that is gone or out of reach and `other_entry_id` the one that turned up; `evidence` keeps what accepting it changed, so that it can be undone.
- Everything the owner makes hangs on `content`, `recording` or `entry`, never on a path.
- A `recording` is one logical session of play. Every video content gets one with a single `rendition`, until a pair of copies is confirmed. PDFs and images never get one.
- `recording.recorded_local` is the local date and time as written in the evidence, without a time zone. It is never converted to UTC. `recorded_precision` says how much of it is known. `image_info.taken_local` works the same way; `taken_utc_offset_minutes` is only set when the file states it.
- `recording.game_origin` and `playthrough_origin` say who chose the value. `owner` also counts when the value is NULL: the owner took the recording out, and grouping must not put it back.
- `recording.game_evidence` says why a recording has its game or none. `recording.reviewed_at` is set once the owner confirmed or dismissed it in the list of new recordings.
- `game.removed_at` and `playthrough.removed_at` mark a game whose creation was undone and a playthrough that was taken apart. The rows stay for history and undo, and no list shows them. `playthrough.folder_entry_id` is the folder it was suggested from.
- A pair of contents has one `copy_candidate`, whatever the relation, and one `content_match` per reason and pair of entries, in either order. A rejected pair therefore stays rejected.
- `copy_candidate.merged` keeps what accepting the pair changed, so that separating the copy gives it back. `rendition.home_recording_id` is the recording a copy had of its own; NULL for an original.
- `media_probe.duration_source` says whether the length comes from the picture or the container. `chapters` are facts of the file, apart from the owner's bookmarks. `full_checked_at` is set once the whole video was read; `full_check_job_id` is the latest request for that.
- A `saved_frame` with `kept` is in the saved store and stays; `deleted_at` marks one the owner removed, which can be put back. The others were only downloaded and go at `expires_at`.
- `dismissed_suggestion` holds the questions the owner does not want to see again, by key.
- A page has at most one `document_page` per `text_source`: embedded text and recognised text (`ocr`) live side by side and neither replaces the other. An image is page 1.
- `document_reading` says why nothing is known about a file yet, such as an offline source. That is never damage. The row goes away once the file is read.
- Of a long PDF, text is read up to page 2000, and pictures and text recognition stop at page 500 (`document_info.recognition_read_to`). The API reports the pages that were left out.
- A `moment` is stored once and reused by bookmarks, search and recaps. Its positions are on the timeline of its `content_id`.
- A `bookmark` points to a moment, to a whole file (`entry_id`), or to one page of a PDF (`entry_id`, `content_id` and `page_number`). Each target has at most one live bookmark. The title and note of a bookmarked moment are on the moment. A page bookmark stays with the version it was made in when the file changes. Carrying the owner's work over to the new version (`runback.sources.versions`) moves it, unless the owner marked that page there as well: then both bookmarks stay as they are, each with its own version.
- `bookmark.deleted_at`, `note.deleted_at` and `saved_search.deleted_at` mark what the owner removed. The rows stay, so a removal can be undone.
- `rendition.offset_ms` is where that copy starts on the timeline of its recording. Copies share the playback position, bookmarks and links only through a `verified` alignment.
- `game_rule` holds owner corrections only; a folder rule points at the directory's entry. A NULL `game_id` there means "not a game, or unknown". `game_assignment` is the result: it can be recomputed at any time, and rules always win. `game_rule.content_id` is the version of the file the owner judged, for a rule about one file.

## History and jobs

- `activity_event` is append-only: triggers reject UPDATE, DELETE and TRUNCATE. A correction is a new event that refers to the old one.
- An event is written in the same transaction as the change. A repeated `idempotency_key` adds nothing.
- At most one job per `kind` and `dedupe_key` is queued, running or paused (partial unique index). Asking for the same work after the job started sets `rerun_requested_at`: when the job ends, a fresh one is queued, so a change that the job did not see is not lost. `rerun_request` keeps who asked for it, the correlation id and the priority.
- Of the jobs that share an `exclusive_key`, whatever their kinds, only one is `running` (partial unique index). The others stay queued.
- A periodic job is started once per target and time slot, in the transaction that updates `periodic_slot`, however many workers there are. Slots that passed while no worker ran are not made up for.
- A failed job needs attention until the same work is queued, running or ended again. The same work is an equal `kind` and `dedupe_key`, or an equal `kind`, `exclusive_key` and `payload`.
- A worker owns a job only while the row carries its `lease_token`. Every commit of a handler checks this, so a worker that lost its lease cannot save late results.
- A job about a file carries `source_id` and its target, so work can be counted and retried per source. A failed scan of one source no longer counts there once a later scan of the whole library succeeded.
- A pause or a worker that shuts down does not use up an attempt. A worker that is killed does.

## Demo and real

The first start stamps `library_mode` in `app_setting`. The API and the worker refuse to start when `RUNBACK_MODE` differs, so demo and real data never share a database. A demo also stamps `demo_library`, with the same rule for `RUNBACK_DEMO_LIBRARY`: the demo libraries share files, so two of them would merge.
