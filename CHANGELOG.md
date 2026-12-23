# Changelog

User-visible changes to Runback.

## Unreleased

- The app starts with Docker Compose as a demo with a synthetic library. Recordings are mounted read-only, and a demo and a real library can never share a database. The app refuses to start when its mode does not match the mounted recordings, or when the demo library differs from the one its database was started with.
- You set a password on first start with the server's setup token, then sign in. Too many wrong tries pause sign-in without blocking browsers you used before, a command on the server resets a forgotten password, and your theme follows you to other browsers.
- Activity history can be filtered, searched and paged, groups the steps of one task, and lets you undo changes where that is safe.
- Background work now runs side by side, survives restarts and crashes, shows the real reason when it fails, and can be paused, resumed, cancelled, reordered and tried again, also for all failed work of one source.
- Images and PDFs show their size, preview pictures and page text, and printed text in pictures and scanned pages is recognised without AI. Locked, damaged and temporarily unreadable files are told apart, files are read again when their folder is back, and pages that were not read are reported.
- You can browse folders and games across years, filter and sort them, search names, page text, recognised text and your own notes, and continue watching where you left off. You can keep bookmarks, notes and saved searches and undo changes to them. Bookmarks, notes and your playback position can move to a file's new version and back.
- Games are recognised from your folders, with the reason shown. You can correct them (whole year folders too), join or split names, group recordings into playthroughs across years, set dates, confirm or separate copies, link pictures and PDFs, and see what still needs a decision. Playthroughs keep their recordings when a folder is renamed. Changes can be undone. Your files never change.
- Videos are checked for damage without reading them completely, get a thumbnail and preview pictures along the timeline, and play from any point, also after a damaged part. The app shows where the picture is missing. Formats that browsers refuse and other sound tracks get a separate version that says what was changed and can be renewed when a later check finds damage. Chapters are shown, and a single picture can be saved at full size.
- Runback finds your recordings in read-only folders, recognises files that were moved, renamed or replaced, and asks before it believes that a year was emptied. A share that is out of reach is shown as offline and does not stop the scan of your other sources. You can hide files, remove folders and add them again, and carry bookmarks, notes and corrections over to a replaced file. Undoing that keeps what you changed since. With real recordings, the app only starts when every folder is mounted read-only.
