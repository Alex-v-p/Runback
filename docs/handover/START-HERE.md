# Runback

Project name **Runback** · Suggested repository `runback`

A private video explorer that makes long personal playthroughs easy to browse, search and relive. Recaps and edits are ways to reuse the moments you find.

This is a product handover for one independent repository. The owner's interview answers are incorporated. The owner supplies the session prompt and decides how the work proceeds. The handover sets the scope and supplies test material. It contains no production application or live connection.

## What's in this folder

- [Owner decisions](OWNER.md) are the reference for priorities and boundaries.
- [Product scope](PRODUCT.md) describes behaviour, real use cases and observable results. The examples are not a page or delivery plan.
- [Shared platform](PLATFORM.md) covers the common stack, AI controls, sign-in, Compose and action history.
- [Integration notes](ENGINEERING.md) distinguish real system concepts from simulated ones.
- [Offline guide](MOCK.md) describes runnable local data sources and tests.
- [NAS and mixed-media guide](ARCHIVE.md) describes the actual SMB organization. [The main browsing fixture](fixtures/mixed-smb/README.md) contains two representative local directory trees with real synthetic media, PDF and image files.
- [Library snapshot](fixtures/LIBRARY.md) describes the historical 77-session catalog. [Directory inference](fixtures/structure/README.md) supplies realistic name patterns and a blind grouping test.
- [Signal Ridge](fixtures/demo/README.md) documents five synthetic MP4s, multiple versions, test moments and one deliberately damaged tail. The movies are bundled. Actual gameplay is excluded.
- Later, a small representative folder on the owner's machine and a private connection from the deployed app to the AI node are useful for assessing scene retrieval and processing speed. Claude does not need NAS, hypervisor or AI-node logins.

## Verify the supplied material

From this folder with Python 3.10+ and its standard library, the commands below run offline. The server check briefly opens a loopback port and exits. Full mock use is described in MOCK.md.

```sh
python3 fixtures/mixed-smb/materialize.py
python3 fixtures/check_library.py
python3 mock/server.py --check
```

All connection details are placeholders or loopback endpoints. No credentials, real household event stream, personal video files, device serials or private network addresses are included. If the owner’s repo already has a CLAUDE.md, keep the handover in its own subfolder to preserve existing instructions.
