# Runback · owner decisions

A private video explorer that makes long personal playthroughs easy to browse, search and relive. Recaps and edits are ways to reuse the moments you find.

## What matters most

1. **Browse the entire library comfortably.** This should be a better everyday way to find and watch the owner's gameplay than digging through files in a general-purpose file explorer. It must be valuable with no AI analysis at all.
2. **Find a scene from memory.** Natural-language, visual and descriptive search should land on specific moments inside long recordings.
3. **Support returning and sharing too.** Getting back into a game after a break and producing finished highlights are desired, secondary uses. Neither should dominate basic browsing.

## Confirmed answers

- Recordings are mostly ordinary gameplay, with no owner commentary. Other videos can be playing in the background. Their speech or sound must not be treated as the owner's voice, a reliable transcript of gameplay or evidence of an event. Game sound and on-screen evidence matter.
- Make analysis general across games. Identify titles from how the owner organizes files. Folder patterns, names, paired versions and owner corrections are stronger signals than an assumption that all games use a particular HUD. Terraria and GTA VI are examples, not the limit.
- Use only the footage, local library structure and optional owner notes or markers. No external guides, wikis, save files, achievement services or future story spoilers. Never invent what the owner meant to do next.
- Generate automatic drafts. Let the owner trim, pin, reorder and replace moments. Give the app multiple style and content options and use the selections to assemble a different result. A single fixed template would miss the request.
- All processing is local. AI runs on the owner's AI node. The app will likely live on TrueNAS or Node 1 with the other services. These are separate deployment roles even if they happen to share hardware. The TrueNAS storage is established. The exact mount points and application host are still open.
- The owner did not prescribe exact searches. The examples in PRODUCT.md are concrete test cases, not statements about what is in the real footage.

## Storage clarification from the owner

Recordings are already on a TrueNAS server accessible via SMB. The yearly datasets should stay as they are. One game can span several years and multiple roots. Support both physical folder browsing and one game-centric index across the years. Recursively index nested folders, PDFs, images and other file types alongside video. Make these searchable and viewable where supported. See [the archive guide](ARCHIVE.md) for the observed names and behaviour. This supersedes any assumption that the earlier 77-item batch was the full collection.

## Known environment and open facts

The owner uses Fedora, OBS and HandBrake, and has recorded PC and console gameplay. Data includes varied lengths, resolutions, names, variable frame rates and multiple renditions. The historical catalog describes 77 recordings. The earlier progress report covers a separate local processing batch. The mounted path, active codecs, language of game content, actual track layout, AI serving interface and available compute must be detected or configured locally. No cloud API, credentials or administrator access are required for these fixtures.

## Shared preferences

Each project gets its own repository and the owner's own Claude prompt. Angular, Tailwind CSS, Python and PostgreSQL are the common stack. Use Docker Compose, English, PC and phone support over LAN/VPN, simple password-hash authentication, AI controls and action history. Additional services are allowed when useful. [Shared requirements](PLATFORM.md) distinguish the requested behaviour from suggested implementation details. Page structure, visual design and the development approach are intentionally left open.
