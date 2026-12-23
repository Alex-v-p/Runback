# Historical inventory fixture

`library.csv` is a metadata-only test set transcribed from the owner’s local HandBrake progress report dated 22 December 2026 at 22:21. It captures one point during an unfinished batch. No files have been inspected or reverified. A future adapter must scan the current library. There is no assumption about its present location, current size or encoding progress.

Run `python3 check_library.py` from this folder to check counts and pairings. A mock storage adapter can return one original asset per row plus one additional asset where `copy_path` is populated. A simulated second scan should yield the same 77 session IDs. Only the separate small demo has playable media. The large fixture must never try to read these invented files.

## Expected results

| Game | Logical sessions | Saved copy | Waiting | Skipped | Tail warning |
|---|---:|---:|---:|---:|---:|
| Terraria | 44 | 20 | 21 | 0 | 3 |
| Grand Theft Auto VI | 30 | 20 | 9 | 1 | 0 |
| Final Fantasy VII Remake | 1 | 1 | 0 | 0 | 0 |
| Firewatch | 1 | 1 | 0 | 0 | 0 |
| Vampire Survivors | 1 | 1 | 0 | 0 | 0 |
| **Total** | **77** | **43** | **30** | **1** | **3** |

- The report lists 582.33 GiB in originals, 189.43 GiB in saved copies and 107.95 GiB saved over those copies’ matching originals. Individual file sizes are display-rounded and retain their KiB, MiB or GiB unit. Summing them will differ slightly. Estimate capacity from this data only for testing.
- The displayed durations add up to 211 h 35 min 59 s. The report rounds the collection to 211 h 36 min. It displays Terraria as 106 h 04 min 30 s and GTA VI as 100 h 27 min 36 s. Summing the rounded rows shifts these subtotals by one second in opposite directions.
- The shortest entries run for 5 and 9 seconds. The longest runs for 5 h 54 min. Keep short clips visible and clamp recap windows at the asset boundaries.
- The source labels comprise 21 × 720p, 54 × 1080p and 2 × 1440p. There are 62 entries labelled 30 fps, 12 labelled 60 fps and 3 labelled variable. Use timestamps for seeking. These labels give no reliable information about the copies’ technical specifications. Codecs, audio tracks, languages, microphone presence, actual frame timestamps, gameplay events and safe end times remain unknown.

## Field conventions and tests

- All media references are invented relative paths. `source/season-a` demonstrates a real organizational pattern where four games share a numbering sequence. The first Terraria recording is file 4. File names need natural sorting. The fifth game uses invented timestamps in 2001 that preserve an ordering challenge, including two recordings on the same day. No personal capture dates are included.
- `playthrough_id` and 1-based `sequence` propose one series per game for testing. They are provisional labels. The owner may correct series membership and order. The mock's `session_id` serves as a stable identity across re-scans and corrections. A production ID should survive renaming and reordering.
- `duration_s`, `height` and `fps_label` represent display values for the source. Never convert a fractional display size into a purported exact byte count. MP4 extensions identify containers only.
- `Saved` means the report showed a verified copy. Present it as a rendition of the same moment timeline. Check time offsets or drift before interchangeable playback. `Waiting` describes a historical batch state. `Skipped` means a copy offered no size benefit. Neither implies unreadable footage.
- `Original` in this fixture marks the three reported damaged tails of numbered files 10, 15 and 24. Preserve their original bytes. Probe a copy locally, distinguish verified readable intervals from unknown or damaged intervals, and restrict automated excerpts accordingly. Variable frame rate alone does not establish corruption.
- Exercise recovery by removing an asset from the *in-memory simulation* and restoring it. Preserve its annotations, distinguish an offline mount from deletion, and avoid reprocessing the same source just because a copy appeared. The historical statuses describe an earlier compression job and should never autonomously enqueue another one.
