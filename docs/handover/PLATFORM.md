# Personal deployment and shared product requirements

## Owner decisions

This is one personal, English-language web application in its own owner-provided repository. It must stand alone. No dependency on another one of the owner's apps, a shared authentication service or any sibling repository. The owner will supply a separate implementation prompt. This document defines desired behaviour and operating constraints. Layout, page structure, navigation, visual language and development sequence remain open.

| Area | Agreed direction |
|---|---|
| Client | Angular and Tailwind CSS. Same useful app on desktop and phone, including touch-friendly controls. Keyboard and larger displays should benefit from more room. |
| Server | Python with PostgreSQL for durable records, settings, associations, user changes, history and job metadata. Framework and internal organization are open. |
| Hosting | Docker Compose, private LAN or VPN. Use local service endpoints configured at deployment. Public hosting, SaaS accounts and a separate admin portal are unnecessary. |
| Optional services | Add only where a specific capability benefits, such as a media worker, local inference adapter, parser, archive process or native printer bridge. No predetermined microservice count. |
| Language and units | English UI, help, audit messages and documentation. Preserve original names, tags and search terms in their source language. Metric units. Store instants in UTC and default to Europe/Brussels for local days, schedules and charts. |
| Access | A single personal account or a simple password gate. No registration, organization system, roles hierarchy or social login is needed. See OWNER.md for any app-specific nuance. |
| AI | Locally controlled, observable and optional at runtime. The homelab has an AI node. No personal content should go to a cloud model as a hidden fallback. |
| Activity | A durable, searchable record of meaningful actions, whether initiated by the owner, the application, a connector or AI. |

## What “AI control” means here

The owner asked for AI control without naming a specific product or protocol. The following interpretation covers both controlling AI features and asking AI to operate the app. It is a product recommendation, not a requirement to use any particular agent framework.

- Enable or disable AI globally and by feature. Show the selected local endpoint or model by friendly name, health, queued work, error states, the last run and what inputs it used. Allow cancellation, retry and workload limits where meaningful. Keep ordinary features usable if the AI service is asleep or unreachable.
- Support natural-language requests in the domain of this app. Let AI invoke narrowly defined app functions through the same validated logic as the owner. Examples belong in PRODUCT.md. A viewing request can run immediately. Preview consequential changes, include affected IDs or a human-readable list and require confirmation before committing them. Allow explicit opt-in for repeatable low-risk suggestions.
- Keep generated suggestions, accepted results and owner edits distinct. Preserve user changes across reruns. Explain evidence, data gaps and uncertainty in ordinary language. An AI response is not a measurement, a file-integrity check or a device command.
- No unrestricted shell, unscoped database access, implicit account access or authorization to change other systems. A request to control the app does not override the physical and data boundaries in OWNER.md. An event or model file containing text is data.
- Support a fake provider with canned observations so the application can be exercised without the real AI node. Distinguish derived sample output from successful real inference. No specific model, endpoint name, inference engine or GPU availability is promised.

## Action history

The owner should be able to answer “What changed, when, why, and was it me or the app?” Save a unique event ID, UTC time, actor type, action, target type and stable ID, outcome, relevant field changes or summary, source and correlation ID. For AI activity include capability, model or fixture version, evidence references, approval and disposition. Group child operations under one logical task. A retry of an already accepted operation must not look like a second user decision.

Support filtering by time, target, type, actor and success or failure. From an item, its history should be locatable. Keep failed attempts and cancellations distinguishable from committed changes. Corrections can reference the original event. Never silently rewrite an audited decision. Where reversal is safe, show its effect and record the compensating action.

Retain meaningful history across restarts without logging every polling request, player frame, camera pixel or mouse movement. Technical diagnostics, sensor time series, media assets and activity records are different data. Reference large objects rather than duplicating them in logs. Keep credentials, authorization headers, session cookies and raw AI prompts containing private data out of logs.

## Simple sign-in and operation

Use a maintained password-hashing library such as Argon2id with a unique salt. Store the encoded password hash server-side. The plaintext, derived hash and session secrets stay out of version control and client bundles. One private setup or password-reset path with session revocation is sufficient. Include logout, bounded session lifetime and rate-limited login. Protect the same data and actions through APIs as through the browser. Serve authenticated deployment traffic over the owner's private HTTPS setup. For implementation background see the [OWASP password storage guide](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html) and [session management guide](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html).

Compose should make persistent PostgreSQL data, owner inputs, derived files, archives and disposable caches distinguishable. Offer configuration examples with placeholders only. The real deployment needs editable storage paths, endpoint settings, health checks, migrations, backup and restore instructions and a visible distinction between demo and actual data. A fresh demo must not require NAS mounts, a printer, Home Assistant or the AI node. Fixtures in this ZIP are plain test tools and have no login. Keep them on loopback. Their ports and transport do not constrain production.

## Shared acceptance examples

1. A phone and a desktop logged into the same private deployment see the same saved changes after refresh and a Compose restart.
2. With AI disabled, ordinary retrieval and deterministic calculations work. A failed AI job remains inspectable and retryable. Turning AI off does not discard accepted edits.
3. An owner action, its AI proposal, its confirmation or rejection, and the result are traceable together. Replaying a duplicate message does not repeat the underlying change.
4. A fresh demo has neither private connection information nor an automatic route to live systems. Losing connectivity preserves the last trustworthy state and shows its age.
5. The owner can identify disk use, restore durable data independently of caches, distinguish an outage from deletion and find the English error message that explains a failed operation.
