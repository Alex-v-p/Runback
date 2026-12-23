"""Everything the sources page shows, read in a fixed number of queries."""

from collections import defaultdict
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from runback.jobs.models import ACTIVE_STATES, Job
from runback.sources.models import Dataset, Entry, ScanRun, Source
from runback.sources.scan import SCAN_KIND
from runback.sources.work import WorkOfKind, work_by_source


@dataclass(frozen=True)
class EntryCounts:
    files: int = 0
    folders: int = 0
    hidden_files: int = 0
    growing_files: int = 0
    unreadable: int = 0
    missing_files: int = 0


@dataclass
class DatasetOverview:
    dataset: Dataset
    counts: EntryCounts
    last_run: ScanRun | None

    @property
    def question(self) -> ScanRun | None:
        run = self.last_run

        return run if run is not None and run.state == "needs_confirmation" else None


@dataclass
class SourceOverview:
    source: Source
    datasets: list[DatasetOverview] = field(default_factory=list)
    work: list[WorkOfKind] = field(default_factory=list)
    scan: Job | None = None


def source_overviews(
    db: Session, *, source_id: UUID | None = None, include_removed: bool = False
) -> list[SourceOverview]:
    statement = select(Source).order_by(Source.display_name, Source.id)

    if source_id is not None:
        statement = statement.where(Source.id == source_id)
    elif not include_removed:
        statement = statement.where(Source.removed_at.is_(None))

    sources = db.scalars(statement).all()
    source_ids = [source.id for source in sources]
    counts = _counts(db, source_ids)
    runs = _last_runs(db, source_ids)
    work = work_by_source(db, source_ids)
    scans = _active_scans(db)
    datasets: dict[UUID, list[DatasetOverview]] = defaultdict(list)

    for dataset in db.scalars(
        select(Dataset).where(Dataset.source_id.in_(source_ids)).order_by(Dataset.relative_path)
    ):
        of_dataset = counts.get(dataset.id, EntryCounts())
        is_away = dataset.health in ("offline", "denied")

        # A year folder whose files were all recognised in another folder: nothing is left to show.
        if is_away and not (of_dataset.files or of_dataset.folders):
            continue

        datasets[dataset.source_id].append(DatasetOverview(dataset, of_dataset, runs.get(dataset.id)))

    return [
        SourceOverview(
            source=source,
            datasets=datasets[source.id],
            work=work.get(source.id, []),
            scan=_scan_of(source, datasets[source.id], scans),
        )
        for source in sources
    ]


def _counts(db: Session, source_ids: list[UUID]) -> dict[UUID, EntryCounts]:
    is_file = Entry.kind == "file"
    is_present = Entry.presence == "present"
    rows = db.execute(
        select(
            Entry.dataset_id,
            func.count().filter(and_(is_file, is_present)),
            func.count().filter(and_(~is_file, is_present)),
            func.count().filter(and_(is_file, is_present, Entry.hidden_at.is_not(None))),
            func.count().filter(and_(is_file, is_present, Entry.stability == "growing")),
            func.count().filter(and_(is_present, Entry.access != "ok")),
            func.count().filter(and_(is_file, ~is_present)),
        )
        .where(Entry.source_id.in_(source_ids), Entry.joined_into_id.is_(None))
        .group_by(Entry.dataset_id)
    )

    return {dataset_id: EntryCounts(*counts) for dataset_id, *counts in rows}


def _last_runs(db: Session, source_ids: list[UUID]) -> dict[UUID, ScanRun]:
    runs = db.scalars(
        select(ScanRun)
        .join(Dataset, Dataset.id == ScanRun.dataset_id)
        .where(Dataset.source_id.in_(source_ids), ScanRun.state.not_in(("running", "cancelled")))
        .ext(distinct_on(ScanRun.dataset_id))
        .order_by(ScanRun.dataset_id, ScanRun.started_at.desc(), ScanRun.id.desc())
    )

    return {run.dataset_id: run for run in runs}


def _active_scans(db: Session) -> list[Job]:
    """The running one first, then the one that is next."""
    return list(
        db.scalars(
            select(Job)
            .where(Job.kind == SCAN_KIND, Job.state.in_(ACTIVE_STATES))
            .order_by(Job.state != "running", Job.priority, Job.created_at)
        )
    )


def _scan_of(source: Source, datasets: list[DatasetOverview], scans: list[Job]) -> Job | None:
    own_ids = {str(source.id), *(str(item.dataset.id) for item in datasets)}

    for scan in scans:
        scope = {*scan.payload.get("source_ids", ()), *scan.payload.get("dataset_ids", ())}

        # Waiting for its time: another look at files that are still being written.
        if scan.state == "queued" and scan.run_after is not None:
            continue

        if not scope or scope & own_ids:
            return scan

    return None
