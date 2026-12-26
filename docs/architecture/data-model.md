# Data model

One PostgreSQL schema, created by the Alembic revisions from `0001` on. Each table's columns are in the `models.py` of its package under `services/backend/src/runback/`; this page gives the overview and the rules that the columns alone do not show.

| Package | Tables | Holds |
| --- | --- | --- |
| `core` | `app_setting`, `request_result`, `installation` | Settings and the `library_mode` and `demo_library` stamps; answers to requests, for when one is sent again; the number of this installation and its last restore |
| `auth` | `owner`, `auth_session`, `known_device`, `login_attempt` | The single account, signed-in browsers and browsers that signed in before (token hashes only), login attempts per purpose |
| `activity` | `activity_event` | What changed, when and by whom |
| `jobs` | `job`, `job_attempt`, `job_checkpoint`, `periodic_slot` | Background work, each try, finished parts, and the last time slot in which each periodic job was started |
| `sources` | `source`, `dataset`, `entry`, `former_path` | Physical location: roots, year folders, files and folders, and where a folder was before |
| `sources` | `scan_check`, `scan_check_source`, `scan_run`, `scan_folder`, `scan_error` | Checks: the whole one, each source in it, each dataset, the folders that were read, and problems |
| `sources` | `content`, `content_match`, `entry_content`, `damage_check` | Content identity: which bytes, possible matches that wait for a decision, which entry held them when and what a check last found there, and the last checks for damage of each file |
| `sources` | `new_file`, `version_answer`, `file_off_list`, `waiting_answer` | What the owner still has to answer or has answered about files, and answers that wait for a check |
| `media` | `media_probe`, `readable_range`, `derived_asset`, `saved_frame`, `moment_picture` | Facts about a video, the files made from it, single pictures the owner saved, and the picture of each bookmark |
| `documents` | `image_info`, `document_info`, `document_page`, `document_page_info`, `text_recognition`, `document_reading` | Facts about images and PDFs, searchable page text, how far text recognition got per page, and reading that is busy or ended without a result |
| `games` | `game`, `game_alias`, `games_apart`, `game_rule`, `game_assignment`, `refused_game`, `playthrough`, `playthrough_tie`, `playthrough_list_seen`, `recording`, `rendition`, `copy_candidate`, `companion_link` | Library meaning |
| `games` | `question`, `question_item`, `dismissed_suggestion` | Questions for the owner with a fixed number, and older dismissals by key |
| `moments` | `moment` | Positions and intervals in a recording |
| `library` | `bookmark`, `playback_position`, `opened_item`, `note`, `saved_search`, `browse_state` | What the owner makes while browsing |
| `library` | `search_text` | What search compares with; recomputable |
| `backup` | `backup_run` | Each run of the backup command |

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
- `source.key` stands in addresses. It is made once from the first name and never changes. One folder is one source: `source.root_path` is unique.
- Left out by the owner (`left_out_at` on a folder or year) is not `access` "excluded". An inner mark survives an outer one.
- `same_as_id` marks a folder or year that is also seen through another source. That other one is read; this one only while it is away.
- `scan_run.state` "held" is a year of which too much is gone: nothing of it is saved, new files included, until the end of the check or the owner decides.
- `entry.first_seen_event_id` names the check that found a file. New files get no history entry of their own.
- A path is unique among `present` entries only: a missing entry keeps its last path as history.
- Only a complete scan of a verified dataset may set `presence` to `missing`. A scan never deletes an entry.
- A move is the same content at a new path while the old path goes missing in a complete scan. The entry keeps its id and gets the new path, and the move is recorded in the activity history. When duplicates make it ambiguous, it is not a move.
- The root folder of a source is an entry too: path `''`, depth 0, no parent.
- `entry.joined_into_id` marks a second record of a file or folder that turned out to be a known one. The known entry took over its path and the owner's work. The second record stays as history, is always `missing`, and no list shows it.
- `entry.hidden_at` and `source.removed_at` are owner decisions that can be undone. They keep every owner edit and never touch a file.

## What the checks found

These facts decide whether a file that Runback made can be made again. The answer itself is never stored: it is worked out at each question, and unknown counts as not certain.

- `entry_content.last_found` is what a check last found at the path of a file, about the bytes it held: there, gone, another file under its name, away or not allowed. "Gone" and "other_file" are proven, and change only when a check sees those bytes there again. "Away" and "not_allowed" are for a file that could not be seen while the rest of its year was read, and never replace those two. A folder that refuses access does not keep its year from being checked completely, so every file below it must say "not_allowed", or it would seem checked. A year or source that is away as a whole is only in `health`. For bytes that a file held more than once, the latest row counts.
- Stopping a source or leaving out a year changes none of this: `last_found`, `presence`, `access`, `health`, `damage_check` and `readable_range` stay as the checks left them.
- `dataset.last_complete_scan_started_at` and `last_complete_scan_at` are the beginning and the end of the last complete check of a year.
- `damage_check` has the last finished check per file, content and kind: "ends" is every check that did not read everything, "whole" one that did. A picture gets "whole" only when it has one frame. A PDF never does in milestone 1, because a check reads only part of its pages. A wrong "whole" could let a last copy go. The same bytes in another folder have rows of their own, and that of the file that would be read decides. Where the damage is stands in `readable_range`, per content, so the place can belong to another file with the same bytes.
- `installation.restores` counts how often a backup was put back; without a row it is 0. `damage_check.restores` and `dataset.last_complete_scan_restores` keep the number that held when the check began, also when it went on after a restore. A finished check is certain only when its number equals that of today. The times are for the texts and never decide this, because a clock can have been ahead. A year without `last_complete_scan_at` was never checked, whatever its number. What the restored records know as gone or damaged stays so.
- `installation.number` is also in a marker in each store of files. No row means no number yet. After a restore the number from the backup holds.

## Content and meaning

- `content` is one row per distinct file content. Exact duplicates, proven by a `full` fingerprint, share it and keep their own entries. Files that only share a `sampled` fingerprint get a row each and a `content_match`. For a possible move, `content_match.entry_id` is the file that is gone or out of reach and `other_entry_id` the one that turned up; `evidence` keeps what accepting it changed, so that it can be undone.
- `content.media_kind` follows the file name, `found_kind` the first bytes.
- A `new_file` row makes a file new, per entry and content. No row: it was there at the first complete check of its year.
- Everything the owner makes hangs on `content`, `recording` or `entry`, never on a path.
- A `recording` is one logical session of play. Every video content gets one with a single `rendition`, until a pair of copies is confirmed. PDFs and images never get one.
- `recording.recorded_local` is the local date and time as written in the evidence, without a time zone. It is never converted to UTC. `recorded_precision` says how much of it is known. `image_info.taken_local` works the same way; `taken_utc_offset_minutes` is only set when the file states it.
- `recording.game_origin` and `playthrough_origin` say who chose the value. `owner` also counts when the value is NULL: the owner took the recording out, and grouping must not put it back.
- `recording.game_evidence` says why a recording has its game or none. `recording.reviewed_at` is set once the owner confirmed or dismissed it in the list of new recordings.
- `game_rule.answer` and `recording.date_answer` say whether the owner accepted what Runback had found ("confirmed") or not ("chosen"). The server compares when the answer is given (`games/answers.py`); later the suggestion may be another one. `date_answer` and `date_answered_at` exist only with a date of the owner, and undo brings them back with it.
- `recording.ever_started` is set once 10 seconds were really played and is never cleared, also not by finishing, starting again or removing the place. A joined recording was started when one of them was; after taking apart, a doubt counts as started.
- `recording.ever_finished` is set once it was watched to its end and is never cleared either. The end of an excerpt counts only for the recording that was made for that file, which shows again after taking the two apart.
- `rendition.played_ms` is how long that file was really played, all times together. That of a recording is the sum over its renditions, so it stays right after a join and after taking apart. It is only added to in SQL, never replaced by a total from the page.
- `recording.suggested_playthrough_id` is a suggestion, apart from the grouping in `playthrough_id`. After a no it stays, with `suggestion_refused_at`.
- `playthrough.order_mode` says whether `recording.position` counts. `playthrough.version` and `game.playthroughs_version` only go up with a save of the owner, never with new files or suggestions.
- `playthrough.closed_reason` and `forwards_to_id` tell an old link why it went and where to go.
- `game.removed_at` and `playthrough.removed_at` mark a game whose creation was undone and a playthrough that was taken apart. The rows stay for history and undo, and no list shows them. `playthrough.folder_entry_id` is the folder it was suggested from.
- A pair of contents has one `copy_candidate`, whatever the relation, and one `content_match` per reason and pair of entries, in either order. A rejected pair therefore stays rejected.
- `copy_candidate.merged` keeps what accepting the pair changed, so that separating the copy gives it back. `rendition.home_recording_id` is the recording a copy had of its own; NULL for an original. `piece_starts_at_ms` is where a short piece begins in the longer file.
- `media_probe.duration_source` says whether the length comes from the picture or the container, or was measured by playing or reading to the end. `chapters` are facts of the file, apart from the owner's bookmarks. `full_checked_at` is set once the whole video was read; `full_check_job_id` is the latest request for that.
- A `derived_asset` has one row per content, kind and `config_key`, except a preview: a new one that holds less than the one before stands beside it with the next `number`. `is_chosen` says which one plays, at most one per key. `detail` holds its sound track, how far it goes and what is left out. `made_at` is when the present file was ready; `created_at` is the first request.
- A `saved_frame` with `kept` is in the saved store and stays; `deleted_at` marks one the owner removed, which can be put back. The others were only downloaded and go at `expires_at`. `holds_picture` marks the one row that stands for the picture at `frame_ms`; two moments can lie within the same picture.
- `made_from` on `derived_asset`, `saved_frame` and `moment_picture` names the file that was read, as it was then. It never holds a folder or a path.
- `dismissed_suggestion` holds the questions the owner does not want to see again, by key.
- A page has at most one `document_page` per `text_source`: embedded text and recognised text (`ocr`) live side by side and neither replaces the other. An image is page 1.
- `document_reading` says why nothing is known about a file yet, such as an offline source. That is never damage. The row goes away once the file is read.
- Of a long PDF, text is read up to page 2000, and pictures and text recognition stop at page 500 (`document_info.recognition_read_to`). The API reports the pages that were left out.
- A `moment` is stored once and reused by bookmarks, search and recaps. Its positions are on the timeline of its `content_id`.
- A `bookmark` points to a moment, to a whole file (`entry_id`), or to one page of a PDF (`entry_id`, `content_id` and `page_number`). Each target has at most one live bookmark, for a whole file one per version of it. The title and note of a bookmarked moment are on the moment. A page bookmark stays with the version it was made in when the file changes. Carrying the owner's work over to the new version (`runback.sources.versions`) moves it, unless the owner marked that page there as well: then both bookmarks stay as they are, each with its own version.
- `copied_from_id` and `left_behind_at` are for carrying work over by copying it: the copy keeps the first `created_at` and names the earlier one, which is then in no list and no count. It does not count for the limit of one live bookmark either, so a version that comes back can be marked again. A row with `left_behind_at` was not removed.
- While the owner types a note, `note.body_before` and `edit_started_at` keep what one history entry for the whole edit needs, with the browser it was done in.
- `bookmark.deleted_at`, `note.deleted_at` and `saved_search.deleted_at` mark what the owner removed. The rows stay, so a removal can be undone.
- `rendition.offset_ms` is where that copy starts on the timeline of its recording. Copies share the playback position, bookmarks and links only through a `verified` alignment.
- `game_rule` holds owner corrections only; a folder rule points at the directory's entry. Without a `game_id`, `no_game` says which of the two: it is not a game, or the owner does not know. A changed rule keeps its row, with a higher `version`. `game_assignment` is the result: it can be recomputed at any time, and rules always win. `game_rule.content_id` is the version of the file the owner judged, for a rule about one file.

## History and jobs

- `activity_event` is append-only: triggers reject UPDATE, DELETE and TRUNCATE. A correction is a new event that refers to the old one.
- `activity_event.context` keeps what an event was about, with the names of that moment (`activity/context.py`); `facts` what its sentence needs besides `changes`; `marks` its second kinds. Undo looks at `changes` only.
- `device_label` and `auth_session_id` name the browser of an owner event or a refused sign-in. `answers_event_id` names the question or absence that ends with this event; `corrects_event_id` is only for undo and corrections.
- `outcome` "rejected" is only the owner's no, which can be undone. "pending" waits for the owner, for work, or for a source that is away. A refused sign-in is "failed".
- Not written down: asking for a check, comparison or new try, pausing, and what a refresh recognised. Stopping a check is.
- An event is written in the same transaction as the change. A repeated `idempotency_key` adds nothing.
- At most one job per `kind` and `dedupe_key` is queued, running or paused (partial unique index). Asking for the same work after the job started sets `rerun_requested_at`: when the job ends, a fresh one is queued, so a change that the job did not see is not lost. `rerun_request` keeps who asked for it, the correlation id and the priority.
- Of the jobs that share an `exclusive_key`, whatever their kinds, only one is `running` (partial unique index). The others stay queued.
- A periodic job is started once per target and time slot, in the transaction that updates `periodic_slot`, however many workers there are. Slots that passed while no worker ran are not made up for.
- A failed job needs attention until the same work is queued, running or ended again. The same work is an equal `kind` and `dedupe_key`, or an equal `kind`, `exclusive_key` and `payload`.
- A worker owns a job only while the row carries its `lease_token`. Every commit of a handler checks this, so a worker that lost its lease cannot save late results.
- A job about a file carries `source_id` and its target, so work can be counted and retried per source. `dataset_id` names the year of that file, so that a year that hangs holds only its own work; without it the job counts for the whole source. A failed scan of one source no longer counts there once a later scan of the whole library succeeded.
- A pause or a worker that shuts down does not use up an attempt. A worker that is killed does.

## Data from before these records

Revisions `0003_facts_to_keep`, `0004_design_records` and `0005_watching_and_previews` filled existing rows as far as the old data told. What it could not tell:

- An answer about a game or date is "chosen", except a review whose history says that the suggestion was confirmed.
- A recording with a place in it at the time of 0003 counts as ever started, also at 2 seconds, and so does one that was joined with it. A short place can be a look at the start or a second time from the start; nothing tells which. So where nothing was finished, "the furthest recording ever started" can lie too far. A place written after 0003 counts from 10 seconds.
- `ever_finished` comes from the present places. A recording that was finished and then started again before the upgrade counts as not finished.
- `played_ms` starts at 0 for everything: it was never kept.
- `made_at` is known only for previews whose job is still there.
- An undo of "back to automatic" that was done before 0005 can have turned a "confirmed" date into "chosen".
- Every file that was present is not new. Only files the owner had answered have a `new_file` row.
- A playthrough with an order saved by the owner is "by hand". `place_by_owner` is false everywhere.
- A name rule without `*` or `?` is "contains". One with them has no `match` and is compared as before.
- Old events have no context, facts, marks or browser, and keep their outcome: an absence was "failed", a refused sign-in "rejected", and a no "succeeded".
- Source keys were rewritten once, so links made before that no longer work.

`0007_checks_and_restores` fills only what the old data proves:

- The beginning of the last complete check of a year is known while the run of that check is still there.
- `last_found` is "gone" for the bytes of a missing file and "other_file" where other bytes were read under the name later. Everything else is empty until the next check. A source that is no longer used gets no next check, but there empty means the same as "there": not now.
- The numbers of restores start at 0.
- `damage_check` starts empty. `media_probe.full_checked_at` still says that a whole check once ended, but not when it began or which file it read.
- `installation` starts empty, `made_from` too.
- Of saved pictures of the same moment, the first one holds the picture. The others stay.

## Demo and real

The first start stamps `library_mode` in `app_setting`. The API and the worker refuse to start when `RUNBACK_MODE` differs, so demo and real data never share a database. A demo also stamps `demo_library`, with the same rule for `RUNBACK_DEMO_LIBRARY`: the demo libraries share files, so two of them would merge.
