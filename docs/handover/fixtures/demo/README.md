# Signal Ridge • a tiny offline video library

The sample movies are already in `generated/`. To make a second set, run this from the directory containing `demo/`. Use an output folder that does not exist yet.

```sh
python3 demo/make_demo.py --out regenerated
```

The generator requires Python 3.9 or newer, `ffmpeg` with the libx264 and AAC encoders, and `ffprobe` on PATH. It needs no Python packages, game assets, network, GPU, account or real recordings. It refuses to overwrite a directory. To repeat the test, choose a fresh name. The design, frame timing, cues and annotations are deterministic. Compressed bytes can differ between encoder builds.

## How to connect it

1. Read `generated/manifest.json`. Treat asset paths as relative to the generated directory. Each row represents a logical session. Each asset has a role, byte count and relative path. The manifest contains answers for testing, including expected decode results.
2. Use `demo/labels.json` as a separate simulated analysis service keyed by `session_id`. Each interval starts at `start` inclusive and stops at `end` exclusive in seconds of presentation time. The annotations, notes and query examples are synthetic. Store them as fixture data with explicit provenance. For a blind detector test, withhold these annotations and score against them afterward.
3. Keep the 77-row historical metadata fixture separate. These five small MP4 files are independent original illustrations. They do not correspond to historical media.
4. The Python command self-checks each file by probing A/V streams and trying a strict decode. It checks a short prefix separately for the damaged file. The final pass line expects four sessions and five assets whose total size stays under 8 MB.

| Session | Generated assets | Useful test |
|---|---|---|
| ridge-01 | 32 s original | A foundation, roof and first light appear in sequence. |
| ridge-02 | 32 s original + lower-resolution copy | The red enemy appears at 9 s. The player falls at 16 s. Cue the same moment in either version and count the event once. |
| ridge-03 | 32 s original | The enemy returns. A blue beam appears at 23 s. Keep these out of a recap shown before session 3. |
| ridge-04 | 12 s declared, damaged near end | The header preserves the intended duration. The first 5 s decode and a full strict decode must fail. The final label is a negative test that must never appear in a reel. |

The source videos use 480 × 270 pixels at 15 fps. The smaller copy uses 320 × 180 pixels on the same timeline. Mono audio contains tone cues and intentional quiet gaps. No speech or transcript is present. A real speech, speaker, comedy or gameplay detection benchmark needs a separately reviewed sample. The on-screen badges make the synthetic tasks much easier.

## Rehearsal

- Select only sessions 1 and 2 as evidence for the catch-up recap before session 3. A possible 45-second edit concatenates session 1 at [8, 15) and [20, 32), then session 2 at [2, 20) and [21, 29). Preserve source offsets across each edit. Remove one source and gracefully offer a shorter recap.
- Compare all three complete runs at 28 seconds. Use the same view at each time. The normalized region in the labels describes the cabin, lookout and panels in x, y, width, height order. The moving character and event banners lie outside that region.
- Run the five queries in the labels. The last query should have no match. A mock search can look up the supplied expected answers for plumbing tests. It provides no evidence of real-world semantic accuracy.
- Play the first few seconds of session 4, then check the damaged tail. Derive a conservative readable range from the decoder. Never take the declared duration or a chosen percentage of bytes as proof of the final readable timestamp.
