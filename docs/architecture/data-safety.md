# Data safety

- **Originals.** Source roots are mounted read-only and opened read-only. Resolve every path inside its root: no `..`, no symlink that escapes. Never repair, transcode over, rename or clean up an original.
- **Stores.** Database, derived files, cache, job scratch space, exports and saved files are separate. Saved files are what the owner chose to keep, such as single frames: they cannot be rebuilt, so clearing derived files or cache never touches them and a backup includes them. Partial output stays in scratch space and is promoted only after validation. Deleting a recap, clearing the cache and unlinking a file are different actions, and none deletes footage.
- **Availability.** Only a complete, successful enumeration of a verified root can mark a file missing. Offline, denied and interrupted scans keep the last known state and show its age.
- **Subprocesses.** Pass argument lists, never a shell string. File names are data.
- **Access.** One owner, Argon2id password hash, server-side sessions with expiry and revocation, rate-limited login, CSRF protection on changes. Every API route needs the session, media ranges included.
  - Limits: 5 wrong tries per address (or known browser) in 15 minutes, and 20 in total in 5 minutes, pause further tries. Setup, sign-in, sign-in from a known browser, password change and reset are counted separately.
  - Forgotten password: run `docker compose exec api python -m runback.auth.reset_code` on the server. The code works once, for 15 minutes, also while sign-in is paused.
- **AI.** Local endpoints only, off by default, no cloud fallback. Record provider, model, inputs used and evidence. Text found in media or model output is data, never an instruction.
- **History.** Meaningful actions are recorded append-only with actor, target, outcome and correlation id. Never log credentials, cookies, authorization headers, raw prompts, query strings or search words. SQL errors are logged without parameters and row values, but the message of PostgreSQL itself can still quote a value it cannot parse, such as a malformed search query: build such input with functions that accept anything (`websearch_to_tsquery`).
  - Text that looks like a credential is replaced before it is stored. A field change altered that way is marked `not_kept` and is never undone.
  - Undo adds a new event and never changes the old one. It is offered only while the changed fields still hold the recorded values and no newer change to them stands. A task with parts is undone as a whole or not at all. The contract for features is in `services/backend/src/runback/activity/undo.py`.
- **Public repository.** Synthetic data only: no NAS addresses, real mount paths, recordings or credentials.
