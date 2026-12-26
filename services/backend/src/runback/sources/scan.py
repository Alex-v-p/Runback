"""The scan job: looks at every dataset it was asked about, then reconciles them together.

    look (no transaction, may take hours)  ->  decide and apply (one transaction)

Nothing changes until everything was seen. An interrupted scan therefore leaves the library as it was,
and keeps only the fingerprints it already took, for the next attempt.
"""

import time
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import ColumnElement, delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from runback.activity.context import contexts_of
from runback.activity.service import APP, OWNER, find_unanswered, record
from runback.core import clock
from runback.core.browser import Browser
from runback.core.db import Json
from runback.jobs.contracts import (
    JobCancelled,
    JobContext,
    JobInterrupted,
    JobPaused,
    LeaseLost,
    RetryableJobError,
)
from runback.jobs.models import Job
from runback.sources.contracts import FileFacts, FileSource
from runback.sources.entries import fingerprint_of_content
from runback.sources.fingerprints import Fingerprint
from runback.sources.locks import scan_lock
from runback.sources.matches import refresh_suggestions
from runback.sources.models import (
    Content,
    Dataset,
    Entry,
    Health,
    ScanError,
    ScanFolder,
    ScanRun,
    ScanState,
    Source,
)
from runback.sources.mounts import require_read_only_sources
from runback.sources.observe import (
    DatasetView,
    KnownFile,
    ScanProblem,
    StabilityRule,
    is_year_folder,
    observe_dataset,
    year_folders,
)
from runback.sources.planning import Question
from runback.sources.questions import QUESTION_ACTION, lost_entries, open_question
from runback.sources.reconcile import DatasetResult, FileChange, Reconciled, reconcile
from runback.sources.scan_requests import ScanRequest, request_scan, trigger_of
from runback.sources.service import announce_content_ready, file_source
from runback.sources.settings import load_scan_settings

LOCK_RETRY_SECONDS = 1.0
SECONDS_BETWEEN_REPORTS = 1.0
FINGERPRINTS_PER_CHECKPOINT = 50
ERRORS_KEPT_PER_RUN = 500
RUNS_KEPT_PER_DATASET = 100

# Nothing in a dataset or source with this health can be relied on to be there.
AWAY: tuple[Health, ...] = ("offline", "denied", "unverified")


# ---------------------------------------------------------------- asking for a scan


# ---------------------------------------------------------------- the job


def run_scan(context: JobContext, request: ScanRequest) -> Json:
    require_read_only_sources()

    def wait_for_other_scan() -> None:
        context.check_stop()
        time.sleep(LOCK_RETRY_SECONDS)

    with scan_lock(wait_for_other_scan):
        scan = _Scan(context, request)

        try:
            return scan.run()
        except JobCancelled:
            scan.close_runs("cancelled")
            scan.record_stopped()
            raise
        except (JobPaused, JobInterrupted):
            scan.close_runs("cancelled")
            raise
        except LeaseLost:
            # Another worker owns the job now, and closes these runs when it starts.
            raise
        except Exception:
            scan.close_runs("failed")
            raise


@dataclass
class _Target:
    """One source in this scan, with its datasets by path."""

    source: Source
    files: FileSource
    datasets: dict[str, Dataset]
    # The whole source, new year folders included, and not only some of its datasets.
    is_whole: bool
    health: Health = "healthy"
    health_detail: str | None = None


@dataclass
class _Known:
    files: dict[str, KnownFile] = field(default_factory=dict)
    has_entries: bool = False


class _Scan:
    def __init__(self, context: JobContext, request: ScanRequest) -> None:
        self._context = context
        self._request = request
        self._started_at = clock.now()
        self._generations: dict[UUID, int] = {}
        self._run_ids: dict[UUID, UUID] = {}
        self._views: dict[UUID, DatasetView] = {}
        self._remembered: dict[str, Json] = {}
        self._unsaved: dict[str, Json] = {}
        self._checkpoint_count = 0
        self._last_report = 0.0
        self._files_before = 0

    def run(self) -> Json:
        self._load_checkpoints()
        targets = self._choose_targets()

        for target in targets:
            self._look_at_source(target)

        self._save_checkpoint()
        self._context.check_stop()

        with self._context.db() as db:
            return _Conclusion(db, self._context, self._request, targets, self._views, self._run_ids).save(
                self._generations
            )

    def close_runs(self, state: ScanState) -> None:
        """For a scan that did not get to its end, so that nothing seems to be running."""
        with self._context.db() as db:
            db.execute(
                update(ScanRun)
                .where(ScanRun.id.in_(self._run_ids.values()), ScanRun.state == "running")
                .values(state=state, finished_at=clock.now())
            )

    def record_stopped(self) -> None:
        """The owner stopped it. What it had seen so far is not in the library."""
        if not self._run_ids:
            return

        with self._context.db() as db:
            job = db.get_one(Job, self._context.job_id)
            source = db.get(Source, job.source_id) if job.source_id else None
            datasets = db.scalars(
                select(Dataset).where(Dataset.id.in_(self._run_ids)).order_by(Dataset.relative_path)
            )
            record(
                db,
                actor=OWNER,
                action="scan.stopped",
                target_type="source" if source else "library",
                target_id=source.id if source else None,
                target_label=source.display_name if source else None,
                outcome="cancelled",
                summary=f"Stopped the check of {source.display_name if source else 'everything'}",
                facts={
                    "years": [
                        {"id": str(item.id), "name": item.display_name, "read": item.id in self._views}
                        for item in datasets
                    ]
                },
                source="sources",
                # Whoever stopped it, not whoever asked for it.
                browser=Browser(job.device_label, job.auth_session_id),
            )

    # ------------------------------------------------------------ what to look at

    def _choose_targets(self) -> list[_Target]:
        with self._context.db() as db:
            # No other scan runs now, so these are from a worker that was killed.
            db.execute(
                update(ScanRun)
                .where(ScanRun.state == "running")
                .values(
                    state="failed",
                    finished_at=clock.now(),
                    detail={"reason": "interrupted"},
                )
            )

            chosen = select(Source).where(Source.removed_at.is_(None), Source.enabled)
            datasets = db.scalars(select(Dataset).order_by(Dataset.relative_path)).all()
            wanted = set(self._request.dataset_ids)
            source_ids = set(self._request.source_ids)
            is_everything = not wanted and not source_ids
            targets: list[_Target] = []

            for source in db.scalars(chosen.order_by(Source.display_name)):
                is_whole = is_everything or source.id in source_ids
                own = {
                    dataset.relative_path: dataset
                    for dataset in datasets
                    if dataset.source_id == source.id and (is_whole or dataset.id in wanted)
                }

                if is_whole or own:
                    targets.append(_Target(source, file_source(source), own, is_whole))

            return targets

    def _look_at_source(self, target: _Target) -> None:
        status = target.files.check("")

        if status.state in ("offline", "denied"):
            is_offline = status.state == "offline"
            target.health = status.state
            target.health_detail = (
                "This folder cannot be reached."
                if is_offline
                else "Runback has no permission to open this folder."
            )
            self._open_runs(target)

            for path, dataset in target.datasets.items():
                view = DatasetView(path, "offline" if is_offline else "denied")
                self._views[dataset.id] = view

            return

        if target.is_whole:
            self._discover_datasets(target)

        self._open_runs(target)
        known = self._load_known(target)
        is_empty_root = status.evidence.get("is_empty") is True

        if is_empty_root and any(entries.has_entries for entries in known.values()):
            # A share that is not mounted leaves an empty folder behind.
            target.health = "unverified"
            target.health_detail = "This folder is empty now. Is the share still mounted?"

        for path, dataset in target.datasets.items():
            self._context.check_stop()
            stability = self._stability(target.source, dataset)
            before = known[dataset.id]
            view = observe_dataset(
                target.files,
                path,
                known=before.files,
                other_datasets=self._year_names(target) if path == "" else frozenset(),
                stability=stability,
                keep_going=self._keep_going,
                remembered=lambda file, facts, dataset_id=dataset.id: self._recall(dataset_id, file, facts),  # type: ignore[misc]
                remember=lambda file, facts, value, dataset_id=dataset.id: self._note(  # type: ignore[misc]
                    dataset_id, file, facts, value
                ),
            )
            self._views[dataset.id] = view
            self._files_before += len(view.files)

    def _discover_datasets(self, target: _Target) -> None:
        """Every source has a dataset for loose items, and one for each year folder."""
        names = [
            name for name in year_folders(target.files.list_directory("")) if name not in target.datasets
        ]

        if "" not in target.datasets:
            names.insert(0, "")

        if not names:
            return

        with self._context.db() as db:
            for name in names:
                title = name or target.source.display_name
                db.execute(
                    insert(Dataset)
                    .values(
                        source_id=target.source.id,
                        relative_path=name,
                        display_name=title,
                        year=int(name) if name else None,
                    )
                    .on_conflict_do_nothing(index_elements=[Dataset.source_id, Dataset.relative_path])
                )

            datasets = db.scalars(
                select(Dataset).where(Dataset.source_id == target.source.id).order_by(Dataset.relative_path)
            )
            target.datasets = {dataset.relative_path: dataset for dataset in datasets}

    def _open_runs(self, target: _Target) -> None:
        with self._context.db() as db:
            trigger = trigger_of(db.get_one(Job, self._context.job_id), self._request)

            for dataset in target.datasets.values():
                generation = db.scalar(select(Dataset.generation).where(Dataset.id == dataset.id)) or 0
                run = ScanRun(
                    dataset_id=dataset.id,
                    generation=generation + 1,
                    trigger=trigger,
                    started_at=self._started_at,
                )
                db.add(run)
                db.flush()
                self._generations[dataset.id] = generation
                self._run_ids[dataset.id] = run.id

    def _year_names(self, target: _Target) -> frozenset[str]:
        """The loose items leave out every year folder, also one that is away right now."""
        listed = year_folders(target.files.list_directory(""))

        return frozenset(listed) | {path for path in target.datasets if is_year_folder(path)}

    def _load_known(self, target: _Target) -> dict[UUID, _Known]:
        known: dict[UUID, _Known] = {dataset.id: _Known() for dataset in target.datasets.values()}

        with self._context.db() as db:
            rows = db.execute(
                select(Entry, Content)
                .outerjoin(Content, Content.id == Entry.content_id)
                .where(Entry.dataset_id.in_(known), Entry.presence == "present")
            )

            for entry, content in rows:
                of_dataset = known[entry.dataset_id]

                # A source that was only ever empty has its root folder and nothing else.
                if entry.relative_path != "":
                    of_dataset.has_entries = True

                if entry.kind == "file":
                    of_dataset.files[entry.relative_path] = _known_file(entry, content)

        return known

    def _stability(self, source: Source, dataset: Dataset) -> StabilityRule:
        with self._context.db() as db:
            stable_after = load_scan_settings(db).stable_after

        # The demo library is complete before the app starts. Files that are added later are not.
        is_first_look = source.origin == "demo" and dataset.last_complete_scan_at is None

        return StabilityRule(stable_after, trust_new_files=is_first_look)

    # ------------------------------------------------------------ progress and restarts

    def _keep_going(self, files_in_dataset: int) -> None:
        now = time.monotonic()

        if now - self._last_report < SECONDS_BETWEEN_REPORTS:
            return

        self._last_report = now
        self._context.check_stop()
        self._context.progress(self._files_before + files_in_dataset, unit="files", stage="looking")

    def _recall(self, dataset_id: UUID, path: str, facts: FileFacts) -> Fingerprint | None:
        saved = self._remembered.get(f"{dataset_id}/{path}")

        if (
            saved is None
            or saved["size"] != facts.size_bytes
            or saved["modified_at"] != _iso(facts.modified_at)
        ):
            return None

        return Fingerprint(facts.size_bytes, saved["kind"], saved["value"])

    def _note(self, dataset_id: UUID, path: str, facts: FileFacts, fingerprint: Fingerprint) -> None:
        self._unsaved[f"{dataset_id}/{path}"] = {
            "size": facts.size_bytes,
            "modified_at": _iso(facts.modified_at),
            "kind": fingerprint.kind,
            "value": fingerprint.value,
        }

        if len(self._unsaved) >= FINGERPRINTS_PER_CHECKPOINT:
            self._save_checkpoint()

    def _load_checkpoints(self) -> None:
        while (saved := self._context.load_checkpoint(self._checkpoint_key())) is not None:
            self._remembered.update(saved)
            self._checkpoint_count += 1

    def _save_checkpoint(self) -> None:
        if self._unsaved:
            self._context.checkpoint(self._checkpoint_key(), self._unsaved)
            self._checkpoint_count += 1
            self._unsaved = {}

    def _checkpoint_key(self) -> str:
        return f"fingerprints:{self._checkpoint_count}"


class _Conclusion:
    """Saves the result of a scan: the entries, the health of every dataset, and the history."""

    def __init__(
        self,
        db: Session,
        context: JobContext,
        request: ScanRequest,
        targets: Sequence[_Target],
        views: dict[UUID, DatasetView],
        run_ids: dict[UUID, UUID],
    ) -> None:
        self._db = db
        self._context = context
        self._request = request
        self._targets = {target.source.id: target for target in targets}
        self._views = views
        self._now = clock.now()

        self._sources = {
            source.id: source
            for source in db.scalars(
                select(Source)
                .where(Source.id.in_(self._targets), Source.removed_at.is_(None))
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        }
        self._datasets = {
            dataset.id: dataset
            for dataset in db.scalars(
                select(Dataset)
                .where(Dataset.id.in_(views))
                .order_by(Dataset.source_id, Dataset.relative_path)
                .with_for_update(key_share=True)
                .execution_options(populate_existing=True)
            )
        }
        self._runs = {
            run.dataset_id: run for run in db.scalars(select(ScanRun).where(ScanRun.id.in_(run_ids.values())))
        }

    def save(self, generations: dict[UUID, int]) -> Json:
        if any(self._datasets[dataset_id].generation != seen for dataset_id, seen in generations.items()):
            # Only when this scan lost its lock, for instance because the database restarted.
            raise RetryableJobError("scan_overtaken", "Another scan finished first. This one starts again.")

        # A source that was removed while it was scanned stays as it was.
        active = {
            dataset.id: dataset for dataset in self._datasets.values() if dataset.source_id in self._sources
        }

        for dataset in active.values():
            dataset.generation += 1

        listed = {
            dataset_id: self._views[dataset_id]
            for dataset_id, dataset in active.items()
            if self._views[dataset_id].state in ("complete", "incomplete")
            and self._targets[dataset.source_id].health != "unverified"
        }
        confirmed, confirmed_dataset = self._confirmed()
        result = reconcile(
            self._db,
            sources=self._sources,
            datasets=active,
            views=listed,
            confirmed=confirmed,
            now=self._now,
        )

        for dataset_id, dataset in self._datasets.items():
            if dataset_id in active:
                self._save_dataset(dataset, result)
            else:
                self._close_run(self._runs[dataset_id], "cancelled")

        for source in self._sources.values():
            self._save_source(source)

        self._db.flush()
        self._record_changes(result)
        refresh_suggestions(self._db)
        self._forget_old_runs()

        # Last: these lock jobs that already wait until this transaction ends.
        for content, entry in result.ready:
            announce_content_ready(self._db, content, entry)

        growing = [dataset_id for dataset_id, changes in result.results.items() if changes.growing > 0]

        if growing:
            self._look_again_later(growing)

        return self._summary(result, confirmed_dataset)

    # ------------------------------------------------------------ the owner's answer

    def _confirmed(self) -> tuple[dict[UUID, frozenset[UUID]], UUID | None]:
        if self._request.confirmed_run_id is None:
            return {}, None

        run = self._db.get(ScanRun, self._request.confirmed_run_id)

        if run is None:
            return {}, None

        return {run.dataset_id: lost_entries(run)}, run.dataset_id

    # ------------------------------------------------------------ health

    def _save_dataset(self, dataset: Dataset, result: Reconciled) -> None:
        view = self._views[dataset.id]
        run = self._runs[dataset.id]
        question = result.questions.get(dataset.id)
        counts = result.results.get(dataset.id, DatasetResult())
        source_health = self._targets[dataset.source_id].health
        # Not updated yet: `_save_source` comes later.
        source_before = self._sources[dataset.source_id].health
        before = dataset.health
        had_same_question = question is not None and self._asked_before(dataset.id, question)

        state, health, detail = _judge(view, question, source_health == "unverified")

        run.detail = {"skipped": view.skipped[:ERRORS_KEPT_PER_RUN]} if view.skipped else None

        if question is not None:
            examples = self._examples(question)
            run.detail = {
                "reason": question.reason,
                "lost": sorted(str(entry_id) for entry_id in question.lost),
                "known_files": question.known_files,
                "examples": examples,
                "is_other_disk": _is_other_disk(dataset.identity, view.identity),
                "unread": sorted(path or "this folder" for path in view.unseen)[:ERRORS_KEPT_PER_RUN],
            }
        elif state == "complete":
            dataset.identity = view.identity
            dataset.last_complete_scan_at = self._now
        elif state == "failed":
            run.detail = {"reason": health}

        if health == "healthy":
            dataset.last_seen_healthy_at = self._now

        dataset.health = health
        dataset.health_detail = detail
        dataset.health_checked_at = self._now

        run.added, run.changed = counts.added, counts.changed
        run.missing, run.moved = counts.missing, counts.moved
        run.seen_directories = sum(item.kind == "directory" for item in view.items.values())
        run.seen_files = len(view.files)
        run.error_count = len(view.problems)
        self._save_errors(run, view.problems)
        self._close_run(run, state)

        if question is not None and not had_same_question:
            self._record_question(dataset, question, run)
        elif question is None and source_health == "healthy" and source_before not in AWAY:
            # A source that goes away or comes back as a whole is one event, not one for every year.
            self._record_health(before, health, "dataset", dataset.id, self._label(dataset), detail)

    def _save_source(self, source: Source) -> None:
        target = self._targets[source.id]
        before = source.health
        health, detail = target.health, target.health_detail

        if health == "healthy":
            states = set(
                self._db.scalars(select(Dataset.health).where(Dataset.source_id == source.id, _is_in_use()))
            ) - {"unknown"}

            if states and states != {"healthy"}:
                health = states.pop() if len(states) == 1 else "degraded"
                detail = "Some folders need attention."

        source.health = health
        source.health_detail = detail
        source.health_checked_at = self._now

        if target.is_whole and target.health == "healthy":
            self._save_complete_scan(source)

        if target.health in AWAY or before in AWAY:
            self._record_health(before, health, "source", source.id, source.display_name, detail)

    def _save_complete_scan(self, source: Source) -> None:
        """Only when every dataset in use was seen completely."""
        in_use = set(self._db.scalars(select(Dataset.id).where(Dataset.source_id == source.id, _is_in_use())))
        scanned = [dataset for dataset in self._datasets.values() if dataset.id in in_use]
        # The loose items are always in use, so without them nothing was scanned.
        root = next((dataset for dataset in scanned if dataset.relative_path == ""), None)

        if root is None or any(self._runs[dataset.id].state != "complete" for dataset in scanned):
            return

        source.last_complete_scan_at = self._now
        source.identity = root.identity

    def _asked_before(self, dataset_id: UUID, question: Question) -> bool:
        previous = open_question(self._db, dataset_id)

        return previous is not None and lost_entries(previous) == question.lost

    def _examples(self, question: Question) -> list[str]:
        return list(
            self._db.scalars(
                select(Entry.relative_path)
                .where(Entry.id.in_(question.lost))
                .order_by(Entry.sort_key, Entry.id)
                .limit(5)
            )
        )

    def _close_run(self, run: ScanRun, state: ScanState) -> None:
        run.state = state
        run.finished_at = self._now

    def _save_errors(self, run: ScanRun, problems: Iterable[ScanProblem]) -> None:
        for problem in list(problems)[:ERRORS_KEPT_PER_RUN]:
            self._db.add(
                ScanError(
                    scan_run_id=run.id, relative_path=problem.path, code=problem.code, detail=problem.detail
                )
            )

    def _forget_old_runs(self) -> None:
        """The history of changes is in activity; the runs only show how recent scans went."""
        self._db.flush()
        position = func.row_number().over(
            partition_by=ScanRun.dataset_id, order_by=(ScanRun.started_at.desc(), ScanRun.id.desc())
        )
        ranked = select(ScanRun.id, position.label("position")).subquery()
        old = select(ranked.c.id).where(ranked.c.position > RUNS_KEPT_PER_DATASET)
        self._db.execute(
            delete(ScanError)
            .where(ScanError.scan_run_id.in_(old))
            .execution_options(synchronize_session=False)
        )
        self._db.execute(
            delete(ScanFolder)
            .where(ScanFolder.scan_run_id.in_(old))
            .execution_options(synchronize_session=False)
        )
        self._db.execute(
            delete(ScanRun).where(ScanRun.id.in_(old)).execution_options(synchronize_session=False)
        )

    # ------------------------------------------------------------ history

    def _label(self, dataset: Dataset) -> str:
        source_name = self._sources[dataset.source_id].display_name

        return source_name if dataset.relative_path == "" else f"{source_name}/{dataset.relative_path}"

    def _record_question(self, dataset: Dataset, question: Question, run: ScanRun) -> None:
        record(
            self._db,
            actor=APP,
            action="scan.needs_confirmation",
            target_type="dataset",
            target_id=dataset.id,
            target_label=self._label(dataset),
            outcome="pending",
            summary=f"{self._label(dataset)} needs a check: {dataset.health_detail}",
            changes={"scan_run_id": run.id, "gone": len(question.lost), "known_files": question.known_files},
            facts={"reason": question.reason},
            source="sources",
        )

    def _record_health(
        self,
        before: Health,
        after: Health,
        target_type: str,
        target_id: UUID,
        label: str,
        detail: str | None,
    ) -> None:
        if after in AWAY and before != after:
            summary = f"{label} is not available. {detail or ''}".strip()
            action = f"{target_type}.unavailable"
        elif before in AWAY and after not in AWAY:
            summary = f"{label} is available again"
            action = f"{target_type}.available"
        else:
            return

        # The same place can also have been away in another way, or have been asked about.
        earlier = find_unanswered(
            self._db, target_type, target_id, [f"{target_type}.unavailable", QUESTION_ACTION]
        )
        record(
            self._db,
            actor=APP,
            action=action,
            target_type=target_type,
            target_id=target_id,
            target_label=label,
            # Away is no failure of Runback: it lasts until the return, which names this entry.
            outcome="pending" if after in AWAY else "succeeded",
            summary=summary,
            answers_event_id=None if earlier is None else earlier.id,
            changes={"health": {"before": before, "after": after}},
            source="sources",
        )

    def _record_changes(self, result: Reconciled) -> None:
        """One event per source that changed, with the files that moved, changed or went missing below
        it. New files are only counted: the first scan would add thousands of events.
        """
        changes: dict[UUID, list[FileChange]] = defaultdict(list)
        totals: dict[UUID, DatasetResult] = defaultdict(DatasetResult)

        for change in result.changes:
            changes[self._source_of(change.dataset_id)].append(change)

        years: dict[UUID, list[Json]] = defaultdict(list)

        for dataset_id, counts in result.results.items():
            dataset = self._datasets[dataset_id]
            years[dataset.source_id].append(
                {
                    "id": str(dataset_id),
                    "name": dataset.display_name,
                    "added": counts.added,
                    "changed": counts.changed,
                    "missing": counts.missing,
                    "moved": counts.moved,
                }
            )
            total = totals[self._source_of(dataset_id)]
            total.added += counts.added
            total.changed += counts.changed
            total.missing += counts.missing
            total.moved += counts.moved

        for source_id in sorted({*changes, *totals}):
            total = totals[source_id]

            if not changes[source_id] and total.added == 0:
                continue

            source = self._db.get_one(Source, source_id)
            counted = {
                "added": total.added,
                "changed": total.changed,
                "missing": total.missing,
                "moved": total.moved,
            }
            words = [f"{count} {name}" for name, count in counted.items() if count]
            parent = record(
                self._db,
                actor=APP,
                action="scan.finished",
                target_type="source",
                target_id=source_id,
                target_label=source.display_name,
                summary=f"Scanned {source.display_name}: {', '.join(words) or 'files came back'}",
                changes=counted,
                facts={"years": years[source_id]},
                source="sources",
            )
            # There is no event per new file, so each one keeps which check found it.
            self._db.execute(
                update(Entry)
                .where(
                    Entry.source_id == source_id,
                    Entry.first_seen_at == self._now,
                    Entry.first_seen_event_id.is_(None),
                )
                .values(first_seen_event_id=parent.id)
                .execution_options(synchronize_session=False)
            )
            contexts = contexts_of(
                self._db, [("entry", str(change.entry_id)) for change in changes[source_id]]
            )

            for change in changes[source_id]:
                record(
                    self._db,
                    actor=APP,
                    action=change.kind,
                    target_type="entry",
                    target_id=change.entry_id,
                    target_label=change.label,
                    summary=change.summary,
                    changes=change.details,
                    context=contexts.get(("entry", str(change.entry_id))),
                    source="sources",
                    parent_event_id=parent.id,
                )

    def _source_of(self, dataset_id: UUID) -> UUID:
        return self._db.get_one(Dataset, dataset_id).source_id

    # ------------------------------------------------------------ afterwards

    def _look_again_later(self, dataset_ids: list[UUID]) -> None:
        """Files that are still being written get another look, also when regular scans are off."""
        wait = load_scan_settings(self._db).stable_after
        slot = int((self._now + wait).timestamp() // wait.total_seconds()) + 1

        # Every scan that sees the same growing file asks for the same moment, so the looks do not add up.
        request_scan(
            self._db,
            ScanRequest(dataset_ids=sorted(dataset_ids)),
            trigger="growing",
            run_after=datetime.fromtimestamp(slot * wait.total_seconds(), self._now.tzinfo),
            slot=str(slot),
        )

    def _summary(self, result: Reconciled, confirmed_dataset: UUID | None) -> Json:
        totals = DatasetResult()

        for counts in result.results.values():
            totals.added += counts.added
            totals.changed += counts.changed
            totals.missing += counts.missing
            totals.moved += counts.moved
            totals.growing += counts.growing

        summary: Json = {
            "directories": sum(run.seen_directories for run in self._runs.values()),
            "files": sum(run.seen_files for run in self._runs.values()),
            "added": totals.added,
            "changed": totals.changed,
            "missing": totals.missing,
            "moved": totals.moved,
            "growing": totals.growing,
            "questions": [str(dataset_id) for dataset_id in result.questions],
        }

        if confirmed_dataset is not None:
            summary["confirmation"] = self._confirmation_outcome(result, confirmed_dataset)

        return summary

    def _confirmation_outcome(self, result: Reconciled, dataset_id: UUID) -> str:
        """`changed`: what was confirmed is not what is there now, so nothing was marked missing."""
        run = self._runs.get(dataset_id)

        if run is None or run.state != "complete":
            return "changed"

        counts = result.results.get(dataset_id, DatasetResult())

        return "applied" if counts.missing or counts.changed or counts.moved else "not_needed"


def _judge(
    view: DatasetView, question: Question | None, is_root_empty: bool
) -> tuple[ScanState, Health, str | None]:
    """The state of the run, and the health of the dataset with a sentence for the owner."""
    if view.state == "offline":
        return "failed", "offline", "This folder cannot be reached."

    if view.state == "denied":
        return "failed", "denied", "Runback has no permission to open this folder."

    if is_root_empty:
        return "failed", "unverified", "The folder above it is empty now. Is the share still mounted?"

    if question is not None and question.reason == "empty":
        return "needs_confirmation", "unverified", "This folder is empty now. Is it still mounted?"

    if question is not None:
        return (
            "needs_confirmation",
            "unverified",
            f"{len(question.lost)} of {question.known_files} files are not where they were."
            + (" Some folders could not be read." if view.unseen else ""),
        )

    if view.was_lost:
        is_denied = any(problem.path == view.path and problem.code == "denied" for problem in view.problems)

        return "incomplete", "denied" if is_denied else "offline", "This folder went away during the scan."

    if view.state == "incomplete":
        return "incomplete", "degraded", "Some folders could not be read."

    return "complete", "healthy", None


def _is_in_use() -> ColumnElement[bool]:
    """Leaves out a year folder that is gone and that nothing is known about any more. One that refuses
    to be opened is there, so it counts. So does the source folder itself, whatever its state.
    """
    has_entries = exists().where(Entry.dataset_id == Dataset.id, Entry.presence == "present")

    return (Dataset.relative_path == "") | (Dataset.health != "offline") | has_entries


def _is_other_disk(before: Json | None, now: Json) -> bool:
    """A hint for the owner only: the comparison of the files decides."""
    return before is not None and (before.get("device"), before.get("inode")) != (
        now.get("device"),
        now.get("inode"),
    )


def _known_file(entry: Entry, content: Content | None) -> KnownFile:
    identity = entry.file_identity or {}
    since = identity.get("since")

    return KnownFile(
        size_bytes=entry.size_bytes,
        modified_at=entry.modified_at,
        device=identity.get("device"),
        inode=identity.get("inode"),
        fingerprint=None if content is None else fingerprint_of_content(content),
        unchanged_since=None if since is None else datetime.fromisoformat(since),
    )


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()
