# The real SMB archive

## Preserve what already works

The source of truth is the owner’s TrueNAS storage over SMB. The owner likes the existing year-by-year datasets. No reason has surfaced to move, flatten, duplicate or rename them. The app supplies a virtual organization layer in PostgreSQL over the existing files. All catalog edits, game aliases, playthrough ordering, notes, thumbnails, OCR, embeddings and edits live outside the source.

The owner supplied screenshots of two accessible locations. These are **display names**, not verified UNC paths or a requirement that every deployment expose exactly two SMB shares. Each year is a separate dataset. A share may expose multiple dataset children. Support one or more read-only roots as actually mounted and bind year datasets independently if needed.

| Visible location | Year branches shown | Examples and edge cases |
|---|---|---|
| `Recordings-Archive` | 2019, 2020, 2021, 2022, 2023 | A loose recovered Terraria MKV is at the root. Both `Beat Saber` and `BeatSaber` occur across years. Older lowercase folders coexist with later capitalized ones. |
| `Recordings` | 2024, 2025, 2026 | Terraria, Genshin, Satisfactory, OuterWilds and other games span years. The 2025 screenshot is partial and 2026 was collapsed. The latter is not evidence that the actual year is empty. |

The full visible set used for testing is in [the mock directory manifest](fixtures/mixed-smb/manifest.json). Screenshot modification dates on several years are much later than the year names. Treat an SMB modification time as a filesystem fact, never automatically as gameplay date. A recovered filename may contain more than one date. Do not silently use the recovery date as the capture year. Preserve all available evidence and let the owner correct it.

## Three different ways to locate one thing

1. **Physical location** — stable configured source ID, year dataset when applicable and exact relative path. The path `Recordings/2025/Terraria/Run B/Notes/Field notes.pdf` is a synthetic example. The exact spelling and source remain visible even after alias changes.
2. **Content identity** — version of the bytes or segment. Maintain a distinct, durable identity when a path changes, and distinguish replacements at the same path. Exact duplicates can share work without losing their two locations. A smaller encode can be the same event timeline with different bytes. A cropped highlight is not necessarily a substitute for the entire recording.
3. **Library meaning** — game, series, playthrough, world, session, clip, companion item and links. Games and runs may cross years. Identically named files or games do not prove a continuing run. One edited game title can correct the collection while leaving the source tree unchanged.

The same lookup should be possible from either the game view or the physical folder. Offer direct search across all roots as well as a scoped search within one directory and its descendants. Preserve the selected year or sibling filters when returning from a file. Carry bookmarks, last position, hand-picked moments and associations across harmless rescans.

## Handling naming differences

- Preserve raw names. For candidate discovery normalize Unicode, case, punctuation, separator runs and familiar compound naming. The distinction between `Genshin` and `genshin` usually should not fragment a search. A normalized key is not a storage key.
- Treat `Beat Saber` and `BeatSaber` as a high-confidence alias example. Offer reversible correction. `MarioKart` must not silently become `MarioKartWorld`, nor `GuiltyGear` become `GuiltyGearStrive`. The two Zelda folders identify different games. Keep `Persona5Royal`, `Persona5Strikers` and `Persona5Dancing` distinct. Short names like `League` or `Peak` need no forced expansion.
- A game folder usually provides inherited context for generic children such as Sessions, Clips, Screenshots, Notes or Exports. A root-level loose file has weaker evidence. A conflicting local hint or unusual subfolder is a reason for uncertainty, not a reason to hide a file.
- Recognize common video containers, especially MP4 and MKV, from metadata and probing. Handle multiple audio tracks and streams that a particular browser cannot play directly. A derived preview or compatible transcode is allowed outside the source with explicit quality and storage information. Never replace the original.

## Mixed files are part of the archive

| Item | Index and lookup | Open behaviour and fallbacks |
|---|---|---|
| Directory | Exact and normalized names, ancestry, child counts, known versus incomplete coverage, year and inherited game | Browse at any depth, including folders containing no video. Empty, excluded, denied and unreachable have separate meanings. |
| Video | Name, game, probable recording time, duration, resolution, stream metadata, previews, detected events and owner annotations | Seek directly to a result, resume, inspect surrounding context and return to the source directory. Retain playable portions after a damaged tail. |
| Image | Filename, format, dimensions, orientation, available dates and optional local OCR and similarity | Thumbnail, full-resolution zoom and nearby images. Keep image hits distinct from video frames. Do not expose location metadata in unrelated exports. |
| PDF | File and document title, page count, extracted text with page offsets, optional local OCR for image-only pages | Show matching snippets and page numbers. Open the selected page or offer the original. Locked, damaged and unparsed files remain discoverable by name. |
| Other | Basic name, extension, size, parent and scan status | Present an explicit unsupported type without attempting to run it. An unreadable sidecar must not abort the folder scan. |

Background videos can contaminate audio or a picture-in-picture region. Do not turn their speech or on-screen text into confident claims about the game. A PDF may be an unrelated document or contain spoilers. Full-library text search can find it, but a gameplay recap may use only the recording and the owner’s explicit notes or markers. Optional AI should make clear which item and page or time supports a match.

## SMB behaviour that matters

- The app backend can index read-only SMB mounts presented to its container. The browser uses app routes and never needs SMB credentials. The mount configuration belongs to the owner’s host. Keep the NAS address, credentials and share paths out of the repo. Configure the AI node to request selected clips or permitted media references through a private local path. It needs no NAS administration.
- Maintain per-root and per-dataset health and scan generations. A healthy parent with an inaccessible child is possible. Discover explicit year roots rather than silently skipping filesystem boundaries. A rule preventing recursion through arbitrary external links must still allow the configured yearly datasets.
- Use incremental directory reconciliation with a manual refresh and bounded rescans. Network change notifications alone are insufficient as the sole recovery path. Record item counts, last successful coverage, progress and individual errors. Avoid rereading terabytes to decide that an ordinary refresh changed nothing. Defer partially written files and retry after they stabilize.
- If an annual mount disappears, retain its metadata and mark availability uncertain or offline. An empty mount directory is not proof of deletion. Disambiguate using configured root identity, verified enumeration and prior coverage. Treat a permission failure or interrupted scan as incomplete. On return, reconcile just that scope and preserve edits. If two mounts expose overlapping subtrees, identify that overlap before double counting.
- Write cache, previews, extracted text, indexes, job checkpoints and finished edits to separate writable stores. Bound cache work and SMB concurrency so opening a video stays responsive during analysis. Record bytes and duration by stage, last successful scan and failures. Avoid persisting real secret-bearing URLs in any record.

## Offline evidence

The [mixed-share rehearsal](fixtures/mixed-smb/README.md) contains real, tiny synthetic files in two local source directories. It exercises traversal and playback, not SMB negotiation. The [historical discovery rehearsal](fixtures/structure/README.md) covers a different local folder layout, while the [77-row catalog](fixtures/LIBRARY.md) is the corresponding labelled snapshot. A separate [synthetic video set](fixtures/demo/README.md) concentrates on moments, time alignment and broken media. Do not add these counts together.

An adequate live check later is an owner-configured, read-only view of **two years for one game**, a PDF and screenshot folder, a single loose file and at least one duplicate rendition. Verify a reconnect, a temporarily unavailable year and a rename using a separate test copy. The coding session itself has no need for direct SMB credentials.
