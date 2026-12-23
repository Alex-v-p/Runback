# Media engineering and live cutover

## What exists

The live archive is on TrueNAS and accessed via SMB. The current visible names and grouping rules are described in [the archive guide](ARCHIVE.md). The owner uses Fedora, OBS and HandBrake, and cares about preserving picture quality and irreplaceable files. A separate local progress report documented a particular batch of 77 recordings totaling about 211 hours 36 minutes. [The snapshot](fixtures/LIBRARY.md) is a calibration and regression dataset. The complete NAS library spans more games and years.

The web app, PostgreSQL and ordinary services will likely run on TrueNAS or Node 1. The AI node handles local AI inference. Prior homelab notes document an RTX 2080 and RTX 3080 in the AI environment. Treat actual free VRAM, installed drivers, model endpoints and other workloads as runtime facts to verify. Do not assume one shared VRAM pool or that the NAS has a GPU. Only the deployed service needs access to a configured local worker and selected media. No infrastructure administrator credential belongs in this application.

## Contracts that survive the move

Implement these as internal interfaces or equivalent abstractions. The harness routes are for development. Claude owns the production APIs.

| Boundary | Demonstration | Real implementation and failure semantics |
|---|---|---|
| Catalog source | 77 rows, no binaries | Enumerate explicitly selected directories. A missing root is offline. Never infer mass deletion. |
| Asset reader | Five local MP4s or mock byte ranges | Read-only mount, safe relative IDs, seekable reads. Return an unavailable range distinctly from end of file. |
| Probe | FFprobe plus bounded decode | Store streams, time base, start offsets, variable cadence, selected track and observed decode intervals per file version. Unknown duration is valid. |
| Analysis worker | Labelled responses, 429 and 503 | Run inference jobs on the private AI node. No cloud fallback. Return time spans with evidence, model identity, version and confidence. |
| Search | Authored events, notes and sample queries | Combine text, visible text, visual similarity and optional semantic matching with game, series, time and exclusion filters. Surface why each match was chosen. |
| Edit and render | Clip list over test files | Persist non-destructive edit decisions. Resolve preferred asset and track only when playing or exporting. Write derived files to an independent destination. |

An example source-linked event, using milliseconds here for readability, would look like this.

```json
{"event_id":"test-moment-07","session_id":"ridge-02","start_ms":9000,"end_ms":16000,
 "kind":"boss","text":"A large red hovering enemy crosses the sky.",
 "evidence":[{"asset_id":"ridge-02-original","at_ms":10500,"source":"fixture-annotations-v1"}],
 "confidence":null,"review":"unreviewed","revision":1}
```

Use half-open intervals. Keep original track time bases and presentation timestamps for accurate seeking. Maintain three distinct clocks for source time, series order and output time. A playthrough break is not recorded time. For an edit, keep each output interval's source span, scale, transition overlap and any audio offset. A click at recap second 12 must be resolvable into the source session and position. Preserve competing evidence and owner corrections. Editing a title or changing session order must not invalidate an expensive decoder cache.

## Ingestion and resilience

1. Save a stable identity for a game, playthrough, session and each rendition. One session can contain several consecutive files or alternative encodes. Do not equate equal durations or similar names with duplicate footage. Use filename hints, stream evidence, optional bounded fingerprints and user confirmation for ambiguous pairs. Link time offsets only after checking alignment. Distinguish renames from genuinely changed bytes.
2. Defer files still growing or open for capture. Probe metadata, generate a sparse seek sheet, then run deeper analysis as a separately visible job. Probe success does not prove a readable ending. Mark unverified, known-good and failed ranges separately. Decode around every export cut. If an alternate is available, make the fallback and quality difference explicit.
3. Isolate input, temporary work, reusable derived media and export destinations. Never overwrite, repair in place, rename, transcode over or clean up original recordings. Show projected output size and available capacity before large work. Partial outputs are private to the job. Validate streams, duration and playable boundaries before promoting the file.
4. Save progress at the stage and chunk level. Include asset version, interval, detector and configuration in task identity. Use leases or equivalent recovery for lost workers, bounded retries and backoff. Preserve successful chunks when a device goes away. Overlap boundaries for long events, then reconcile candidates by source span. Explicitly test the end of one chunk and beginning of the next. A repeated observation must not create a second highlight.
5. Provide pause, cancel, reprioritization, retry failed ranges and resource limits. A low-cost pass should run without an accelerator. Start with one worker per assigned device, never pool unrelated GPU memory by assumption. Keep catalog use responsive while workers are stopped. Let the owner limit competing work on the AI node and SMB reads separately. Report which pipeline stages are actually complete.

## Analysis worth the compute

A full second-by-second sweep of the rounded historical rows yields 761,759 samples. One every five seconds yields about 152,352 before boundary adjustments. Some deaths and HUD messages are far shorter than five seconds. Benchmark a cheap change signal, OCR regions, audio transients and scene cuts to trigger denser rechecks. Persist coverage. Avoid passing every frame to a large model.

- Record source evidence for candidate events. Separate observations such as a death screen from hypotheses such as a funny mistake. Titles, subtitles and an optional summary are derived artifacts. A low-confidence claim needs a link to the scene and a correction path. Never make up the next objective.
- There is **no owner commentary**. Discover track structure, subtitles, dialogue and HUD text. Other videos can play in the background. Treat speech and audio peaks as weak contextual signals, never direct statements by the player. A clip of an unrelated speaker mentioning a different game should not relabel the session or create a false scene hit. Retain track provenance. If game and background audio are mixed, explain that limitation and offer muting or an alternate mix for export. Prefer visual evidence, location continuity, events, OCR and owner markers over incidental speech.
- Merge repeated detections of the same encounter. Distinguish a menu, loading screen or paused scene from a significant static build. Rank narrative moments, variety, novelty and owner pins. A loud soundtrack alone is weak evidence of comedy.
- For building comparisons, choose an anchor region and look for stable scene landmarks, translation and scale. Mask HUD, sky, movable characters and transient effects where possible. Reject weak alignments. Offer a manual crop and three synchronized stills before attempting a time-lapse. Mark gaps between visits, do not fabricate unrecorded construction.
- Measure on owner-reviewed clips separately from the sample. Report top-3 retrieval, first-hit time error, missed events, false positives per hour, unsupported claims, compute time per source hour and generated bytes per hour. Test a no-match question. Keep evaluation clips separate from tuning material.

## Safe cutover

1. **Offline verification.** Build from the bundled files and run [the offline checks](MOCK.md). No NAS administration, SSH or Proxmox credentials are needed.
2. **Local proof.** A later validation can run on the owner's infrastructure against a read-only test folder containing a short, representative capture, a second encode and a clip with typical UI/audio. An exported probe manifest can resolve many compatibility questions without sharing media. Remove paths, titles and recording tags from anything the owner chooses to send elsewhere.
3. **Pilot.** Benchmark a selected representative segment on the intended worker. Check hardware decoding, free space, audio selection, time-to-first-search, quality of suggested clips and cancellation. Estimate full-library cost from measured throughput. Do not launch a full scan automatically.
4. **Expand.** Map read-only sources separately from the writable app database, cache and exports. Test mount loss, changed permissions, service restart and backup recovery. Keep edits, annotations, account data and source identities backed up. Cache may be rebuilt. Disconnect by stopping the worker and unmounting only the application source. The original archive remains usable without the application.

Use [FFprobe's output and stream selection reference](https://ffmpeg.org/ffprobe.html) for inspection and [FFmpeg's filter reference](https://ffmpeg.org/ffmpeg-filters.html) for trim, timestamps, scaling, audio and concatenation. Verify the available features against the actual installed build. None of these tools provides gameplay understanding on its own.
