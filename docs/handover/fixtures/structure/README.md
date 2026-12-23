# Blind file discovery rehearsal

These are naming patterns from a historical processing batch. For the actual yearly SMB organization see [the separate share fixture](../mixed-smb/README.md). Use this folder to test ambiguous loose input. No NAS, model or media reads are required.

1. Feed **scan.json** to a mock directory walker as an unordered listing. Build the tree from the relative path segments, preserve the displayed names and let people find any file before inference finishes. Do not open or create these paths. A missing file in this fixture is expected.
2. Keep **expected.json** out of inference. Use it afterward to check pairing and game assignments against the historical report. Its IDs cross-reference [library.csv](../library.csv). This is another view of the same 77 recordings, never a second batch to append. The playable Signal Ridge clips belong to a separate fictional collection.
3. Test **conflicts.json** one case at a time. Pass only each case’s observations to the importer. These are invented challenges, including the folder alias `GTA6` and unfamiliar games. They are separate from the 120-file listing.

## Which cues were real?

The report and a directory-name check agree on these patterns. No footage was opened. The example timestamps are invented, with two files per fictitious day. Session numbers preserve the original numbering pattern. Displayed sizes are rounded. Simulated copy durations reuse the source’s rounded duration. They are not measurements of the copy.

| Relative example | How to read it |
|---|---|
| `Vice/Vice_Session_4.mp4` | One mixed folder holds 47 captures. The first three belong to Vampire Survivors, Firewatch and Final Fantasy VII Remake respectively. Numbers 4–47 were labelled Terraria. Never encode these ranges as discovery rules. |
| `HandBrake/Terraria/Vice - Session 04.mp4` | The derivative includes a strong game-title clue. Normalize separators and leading zeros for matching only. Preserve both files. |
| `GTA-recording/2001-03-01 08-00-00.mp4` | Thirty dated sources. The folder suggests a franchise. The edition needs supporting evidence. Use the complete local timestamp for provisional order. No timezone is encoded. |
| `HandBrake/Grand Theft Auto VI/2001-03-01 08-00-00.mp4` | A derivative keeps the source basename and names the edition in its parent. A same-day match alone is insufficient. |

## Suggested evidence priorities

Keep the physical tree, inferred game, run membership, ordering and copy linkage independent. Give a saved owner decision precedence over automated suggestions. For **game grouping**, favor persistent main-screen cues and titles on verified renditions. Give a consistent named parent medium weight and a mixed parent or neighboring number little weight. Treat background video, incidental speech and unrelated overlays as unreliable. With no commentary, scene retrieval should work from imagery and time-linked on-screen text. A future local AI worker can add evidence asynchronously without delaying browsing.

For **copy grouping**, use a derivative folder, distinctive normalized stem and compatible duration to generate candidates. Confirm with separated matching content samples, measured time alignment or owner approval. If evidence conflicts, retain both items with a review reason. Grouping changes should be reversible and never alter the files. Sort numerically within a series so 10 follows 9. Clock changes and ties deserve an editable order.

The blind run has **120 visible assets, 77 source paths and 43 unambiguous candidate pairs** under these naming conventions. Only the answer key supplies definite links. An honest metadata-only importer can leave games and copy links provisional. Measure correct assignments, wrong assignments and abstentions separately. After confirmation, expect 77 sessions across five games with no duplicate scene hits. Shuffle, rescan, and verify that paths, corrections and logical identities survive.
