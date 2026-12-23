# Runback

## The reason to open this app

A recording might be in one of eight year datasets, inside a nested folder, under a name the owner has half forgotten. The owner wants to browse that entire collection more comfortably than in a generic file explorer and jump straight to scenes they remember. This should work even if recap generation has never run. A polished recap, a return-to-game briefing, a base comparison and an export are additional uses of the same searchable evidence.

**Keep the NAS organization.** The owner likes the existing structure. The videos already live on TrueNAS and are accessible over SMB. Two visible roots, `Recordings` and `Recordings-Archive`, contain yearly datasets. A game can span years and both roots. Folders also contain nested directories, screenshots, PDFs and other files. The 77-session progress report is a separate historical sample of one processing batch, never the size or boundary of the whole NAS collection.

### 1. Find any recording, folder or companion file

**Physical browsing.** Open a source, dataset, year, game folder or arbitrary subfolder exactly as stored. Preserve original names, punctuation, case, empty containers and loose files at any level. Keep a location reference, previous browse position, sort order and a way to return to a source folder from a search hit. Natural sorting puts episode 10 after 9. Filtering by game, file kind, date or year, length, resolution, source and analysis state should not depend on AI. Include quick previews, seek sheets, resumable playback, recent items, bookmarks, multi-select and saved searches. Keep the unfiltered original available without downloading a long file to the phone first.

**Game-first browsing.** A title is a virtual collection across every available year and dataset. “Minecraft” should bring together `minecraft` and `Minecraft` from multiple years while retaining each original path and the option to narrow to 2020 or the archive. Reaching the end of one calendar year must not terminate a playthrough. The same game can also contain multiple worlds, characters, runs or restarts. Allow reversible grouping, splitting and ordering in app metadata. Never require moving files, renaming folders or rebuilding the NAS tree.

**Game recognition.** Infer titles primarily from the owner’s folder structure. Use recorded aliases, path context and paired versions. Retain the evidence and confidence. Compare names with case folding and safe normalization but keep the exact display text. A similar name is a clue, not permission to merge two titles. Explain why a title was suggested. Let a correction stick to a folder, a pattern, a session or an individual exception. New games must work without developing another detector. Keep unknown games browsable.

**Mixed media.** A folder can contain videos, image sequences, PDFs, subfolders and unknown files. Find them together or by type. Images deserve orientation-aware thumbnails, dimensions, zoom, an optional local text index and a link back to their containing folder. PDFs need page counts, page-level text indexing, hits with contextual snippets and an action that opens the matching page. Scanned pages can use optional local OCR. Include file-level entries for locked, unsupported, corrupt or temporarily inaccessible documents. Never treat a PDF or screenshot as a gameplay session. Offer an explicit link to a recording or run, with provenance for suggested associations.

**Scope of evidence.** Companion files are first-class library search targets. They are not automatic story evidence. An unrelated guide in a directory cannot inject future spoilers into a recap. Search results distinguish a file, a matching page, an image, a note and an actual timestamp. Gameplay claims and scene edits depend only on recorded footage and owner notes or markers.

**Examples from the owner’s structure**

- Find all years for Genshin, include the lowercase archive locations, and filter down to videos only.
- Open the exact Minecraft screenshot folder from a cross-year search, then return to the same search.
- Find a term on page two of a nested PDF and open that page. It must not add anything to the recorded playtime.
- Search for Terraria even when one MKV is sitting outside a year folder at the archive root. Show a recovery filename as uncertain evidence, with original and recovery dates distinct when available.
- Keep Persona5Royal, Persona5Strikers and Persona5Dancing distinct. Do the same for similar franchises such as MarioKart and MarioKartWorld.
- Show a location and the last usable metadata when a single SMB dataset becomes unavailable. Let every healthy dataset keep working.

### 2. Moments and natural-language retrieval

Store a moment once. Reuse it for bookmarks, search, recaps and highlight projects. Suggested types include boss encounter, repeat attempt, death, victory, achievement, visual change, location visit, objective, unusual action and funny candidate. A long encounter can include smaller moments. Preserve the start of the attempt and the actual payoff separately.

Support optional scope by game, playthrough, session range, date, place, event type and review status. The following are search tests. Whether the real footage contains matching events is unknown.

- “Show the first time I came home after building the lookout.”
- “Find the deaths just before I finally won that fight.”
- “Find the chase where I lost the car near the water.”
- “Show the same part of my base before and after the roof changed.”
- “Show only the times I marked as funny, excluding menus and loading screens.”

Prefer one strong result with a useful timestamp to a screenful of adjacent duplicate frames. Let the owner see more context, correct a false positive, merge two hits and flag a missed moment. Learn from corrections without relabelling another playthrough automatically. A literal note or visible text match must remain usable when the semantic index is rebuilding.

### 3. Cinematic recap and return-to-game briefing

Default to the range the owner selected. A recap of the previous session, a catch-up across several sessions and an entire-playthrough reel are different requests. Offer a short cut around 45 seconds in the demo and allow longer cuts in production. Scale to available evidence. Never fill time by repeating clips, including future sessions or inventing dialogue.

An automatic edit should make a specific choice about what matters. Identify setup, setback, change and outcome when supported. Avoid showing ten identical attempts unless the struggle itself is the story. Preserve enough lead-in and aftermath to understand each clip. If requested, return a plain-language catch-up with clickable source evidence. Do not name a boss, location, achievement or future quest solely from a weak visual cue.

Treat the selected cutoff as a boundary for captions, suggestions, search, thumbnails, summaries and comparison stills. If returning at the start of session 3, the signature moment in session 3 must stay out of the catch-up recap. An owner-initiated entire-series retrospective can intentionally include later material.

### 4. Authoring and exports

A draft can be accepted immediately, replaced with a different style, or refined. Pin a scene, remove it for this draft only, request another suggestion, adjust boundaries, split a clip, reorder, undo, compare versions and preserve manual overrides after regeneration. Keep a chronological option even if a more cinematic draft changes the order.

Select style, source range, length, pacing, spoiler cutoff, preferred moments, caption treatment and sound options before generating a draft. A **cinematic** cut spends time on a setup, composition and a payoff. A **catch-up** favours chronology and brief factual captions. A **funny montage** favours a setup and unexpected outcome with tight cuts. A **retrospective** shows progress across multiple sessions and years. These are sample presets. Changing a preset should affect selection and timing, not just titles. Preserve pins across changes. Keep original game sound available. Optional owner-provided music and narration are editing choices, never external game facts. Make mixing choices explicit. Preserve source-quality options for final output and use lower-resolution derivatives only for previews or explicit selection. Do not silently downgrade 1080p or 1440p footage to 720p. Preview the export duration, size estimate, included tracks and rendering limitations. Keep exports private and local unless the owner explicitly requests another destination.

### 5. The base over time

Pick a place in an earlier session. Find future views of that place, show the strongest matches with timestamps and let the owner discard wrong matches or align manually. Start with before/after and three comparable stills. Grow into a scrub-through or time-lapse covering multiple visits. A jump between two captures is an interval where the change occurred, not necessarily the exact construction time. Distinguish a new structure from a camera shift, nightfall, changed zoom, particle effect or player passing through.

### 6. Resource and data control

Make progress visible in work units the owner understands, such as sessions indexed, hours analyzed, footage remaining, storage used and jobs needing attention. Allow choosing one game, one session or one range to prioritize. Deleting a generated recap, clearing a cache and unlinking an original are different operations. None should delete personal footage. No account with access to the owner's infrastructure is needed for development.

## AI controls and outcomes

A request such as “Show me every year I played Minecraft, then find the earliest clip with a tower near water” combines a deterministic folder lookup with visual retrieval. Make those two operations distinguishable. “Make a one-minute cut of that run before I finished the tower” should propose source spans, disclose uncertain interpretations and offer review. “Leave out scenes with the background video” can flag suspected intervals, but cannot promise source separation when audio was mixed. An accepted edit, an alias correction, an export, a skip, an AI job and an index change all leave distinct activity records.

## Observable acceptance cases

| Question | Evidence of a useful result |
|---|---|
| Can I use this as my normal library with the AI node off? | All roots, nested items, game collections, media actions, filename and extracted text search, bookmarks and manual edits remain usable. |
| Can it rediscover an existing library? | The blind historical scan and the corresponding 77-row reference describe the same set. A repeat import adds no duplicates. Real SMB sources are independent of this sample. |
| Does the scene search understand actual evidence? | In Signal Ridge the first red encounter points to run 2 at second 9. A fishing request has no supporting evidence. The same hit appears once across two renditions. |
| Can I curate and export? | Change style, pin a shot, replace another, adjust a cut, reopen after restart and export. The 45-second example references runs 1 and 2 only. Each cut resolves to its source. |
| Can I track a build? | Compare second 28 across the three healthy runs. Distinguish the existing cabin, new lookout and later panels. Flag weak matches in unrelated footage. |
| Can I trust the index? | Drop one annual dataset during a scan. Preserve prior items and annotations, flag the gap, index other years, restore the dataset and reconcile without duplicates. Do not select the missing ending of the damaged test file. |
| What is the real cost? | Report measured throughput and storage per hour for a local sample. Do not extrapolate model accuracy from prewritten labels, clean test images or synthetic badges. |
