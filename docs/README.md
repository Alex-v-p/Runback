# Context map

Read the section you need. Each requirement has one owning document.

- **[Handover](handover/START-HERE.md)**: what Runback is for and must do. [OWNER](handover/OWNER.md) sets priorities, [PRODUCT](handover/PRODUCT.md) the behaviour and acceptance cases, [PLATFORM](handover/PLATFORM.md) sign-in, AI controls and history, [ARCHIVE](handover/ARCHIVE.md) the NAS structure, [ENGINEERING](handover/ENGINEERING.md) media and integration notes, [MOCK](handover/MOCK.md) the offline data. The bundled fixtures live next to it. Where the handover and Alex differ, Alex wins.
- **Architecture**: [overview](architecture/overview.md) (processes, code placement, contracts), [data model](architecture/data-model.md) (tables and their rules), [data safety](architecture/data-safety.md) (originals, secrets, AI, history), [media](../services/backend/src/runback/media/README.md) (how videos are checked, previewed and played).
- **Development**: [containers](development/containers.md), [testing](development/testing.md), [commits](development/commits.md).
- **Workflows**: [quick changes](workflows/quick-changes.md) for local sessions, [orchestration](workflows/orchestration.md) for long runs.
