# Two offline share roots

Browse `shares/Recordings` and `shares/Recordings-Archive` as two distinct read-only sources. A filesystem adapter is sufficient. There is no SMB client, network connection or sign-in. Keep the fixture metadata outside the indexed roots.

The visible year and game directory names follow the owner’s screenshots. The archive covers 2019–2023. The other root shows 2024–2026. Only the visible part of 2025 is represented. The collapsed 2026 branch is intentionally empty here. No claim is made about its actual contents. Numbers in the loose recovered file’s name are invented. The nested folders, files and all content are synthetic. Signal Ridge provides every frame. Game labels test navigation and should never be used to benchmark game recognition on these clips.

## Verify or recreate

Run these commands from the handover root. Python 3.10+ suffices for the first two. The last also needs FFmpeg, ffprobe and Poppler’s pdftotext.

```sh
python3 fixtures/mixed-smb/materialize.py
python3 fixtures/mixed-smb/materialize.py --out example-shares
python3 fixtures/mixed-smb/materialize.py --probe
```

The second command copies the included media and restores empty directories if an extractor skipped them. Choose a fresh local destination each time. Combine `--out` and `--probe` to test a rebuilt tree. [The manifest](manifest.json) records every directory, relative file path, byte count, checksum and expected probe result.

## Expected behavior

- Display **90 directories** including both share roots, eight year folders, 74 visible game/year folders and six invented subfolders. Discover **11 files** across both sources. A loose MKV at the archive root must appear despite lacking a year folder. The recovery suffix cannot prove damage or capture date.
- Preserve physical paths. Search `minecraft` across both roots and match both cases. Suggest `Beat Saber` and `BeatSaber` as aliases. Do not silently combine distinct editions such as `GuiltyGear` and `GuiltyGearStrive`.
- Open five MP4s and one MKV. Sort 2 before 10 under `Recordings/2024/Terraria/Run A`. At second 9 of Session 10, a red enemy appears. The Mobile version shows the same event at the same time. Keep both paths while avoiding duplicate hits. Other files named Session 2 have different content. Partial excerpts do not establish interchangeable playback.
- Open both `Lookout.png` images and the JPEG. Compare the tower in Run A to the beam in Run B. Search for **copper lantern at the east lookout** in `Recordings/2025/Terraria/Run B/Notes/Field notes.pdf`. Jump straight to page 2. Keep the unknown `.ridge` sidecar visible with a graceful unsupported state.
- Simulate disconnecting only the archive adapter. The live root should keep working. Reattach and rescan without duplicating files or losing corrections.

This is a third test mode alongside the metadata-only catalog and the small Signal Ridge playback demo. It reuses synthetic video content. Do not import all three into one benchmark library or sum their counts.
