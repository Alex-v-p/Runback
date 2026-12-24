# Media

What the app knows about a video, the files it makes from it, and how a browser gets both. Tables: `media_probe`, `readable_range`, `derived_asset` (shared with `documents`) and `saved_frame`.

## What happens to a new video

| Job | Starts | Reads |
| --- | --- | --- |
| `media.check` | by itself, once per content | headers, the first 3 s and the last 3 s |
| `media.pictures` | after the check | one frame per picture: a thumbnail and at most 240 frames for seek sheets |
| `media.full_check` | only on request, or after a failed ending | everything |
| `media.preview` | on request | everything that is repackaged or converted |
| `media.save_frame` | on request | around one moment |
| `media.clean_cache` | every hour | nothing |
| `media.retry_checks` | every 6 hours | nothing; it queues `media.check` again for videos that no attempt could check |

The result of each job lists its stages with seconds and bytes read from the recording.

## Which parts can be played

- A strict decoder on one thread reads the part, because the result of decoding damage with several threads differs from run to run. A damaged frame is absent, never repaired. A gap counts as damage only when the decoder complained; otherwise it is a still screen.
- A complaint does not say which moment it is about. A gap is damage when the container holds a picture there that could not be decoded. When that is not certain, the piece is decoded alone, in ever smaller steps down to a second.
- `readable`, `failed` and `unverified` together cover the whole declared length. The last second before damage is `unverified`: players read ahead.
- An error of the file system is never stored as damage. FFprobe can end without a word after one, so a part that looks damaged or ends early, or a single picture that seems to be missing, is read directly through its source and decoded a second time. Only the same result twice counts; otherwise the job tries again later.
- "Not a video" is saved only when the probe says so twice and both ends of the file can be read directly. A probe that was ended by a signal or ran out of memory is tried three times; after that, with both ends readable, the file is saved as unreadable. A file that could not be read is tried again after ever longer pauses, at most a week.
- A probe that takes too long is tried three times. After that the video is listed as `not_checked`, not as unreadable. `media.retry_checks` tries it again when its source is there, as a scan does not announce an unchanged file a second time. A request for a full check tries it at once, so the check-up list can offer that.
- Positions count from the start of the file's own timeline, in milliseconds.

## Limits on FFmpeg

`process.py` gives each run a time, memory and output limit. `ffmpeg.py` allows the `file` protocol and a short list of containers only, so a playlist named `clip.mp4` is refused and nothing it points to is opened. A chunk of footage may take ten times its playing time; a probe or a frame 60 s.

## Versions for the browser

`playback.py` picks the least invasive one per sound track: the original, a repackaged copy with the same picture, or a converted picture of at most 720 lines. The API says which, and the original stays available. A version is checked at both ends before it is offered, and its size is limited to twice the estimate.

Known damage is left out of a version, and all other footage keeps its time. `gaps` says where it has no picture of its own; with an unchanged picture that lasts until the next key picture. `covers_until_ms` says where it stops when nothing after that can be read.

A version remembers the damage it was made with. When a later check finds other damage, `is_outdated` is true. Asking for the version again makes a new one. The old file stays, also after that: no version is removed by itself.

There can be two versions with the same `config_key`: `number` tells them apart and `is_chosen` says which one plays. Work on a version therefore goes by the id of its `derived_asset`, never by its key, and its file is named by that id. Nothing removes a file by the start of a key.

## Chapters

Read by FFprobe and stored as facts of the file, apart from the owner's bookmarks. Tested with generated files:

| Container | Keeps chapters with titles |
| --- | --- |
| MP4 | yes |
| Matroska (`.mkv`) | yes |

Not known: whether any of the owner's own recordings hold chapters, and whether their recorder writes marks in another form that FFprobe does not list as chapters. Versions made for the browser leave chapters out; the player takes them from the API.

## Pictures

A place in a seek sheet shows the picture that was on screen then, also when that one appeared long before. Only a damaged place stays empty.

Thumbnails, seek sheets and versions are in the `derived` store and are made again when their files are gone. A kept frame is in `saved`, which nothing clears. A frame that was only downloaded is in `cache` for a day.
