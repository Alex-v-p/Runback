"""Copies of a recording: the owner confirms, refuses or separates them, and a job checks the pictures."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from runback.activity.service import OWNER, Actor
from runback.core import clock
from runback.core.errors import Conflict, NotFound
from runback.games.alignment import AlignmentResult, compare
from runback.games.changes import ChangeSet, Part, save_event
from runback.games.decisions import MAX_BULK_ITEMS, Saved, recording_label
from runback.games.frames import frame_reader
from runback.games.models import CopyCandidate, Playthrough, Recording, Rendition
from runback.games.refresh import lock_library, refresh_library
from runback.jobs.contracts import JobContext
from runback.jobs.service import enqueue
from runback.media.models import MediaProbe
from runback.sources.contracts import ContentUnavailable
from runback.sources.models import Entry
from runback.sources.service import open_content

ALIGNMENT_JOB = "games.check_alignment"

NOT_CHECKED = {
    "offline": "Not checked: the file is on a source that is offline.",
    "missing": "Not checked: the file is gone.",
    "denied": "Not checked: the file may not be read.",
}


class AlignmentPayload(BaseModel):
    content_id: UUID


@dataclass(frozen=True)
class AcceptedPair:
    candidate_id: UUID
    # Which playthrough stays, when the two are in different ones.
    playthrough_id: UUID | None = None


@dataclass(frozen=True)
class _Merge:
    copy_content_id: UUID
    source_id: UUID | None
    changes: ChangeSet = field(repr=False)


def accept_pairs(db: Session, pairs: Sequence[AcceptedPair], *, actor: Actor = OWNER) -> Saved:
    """Shows both files as one recording. Nothing is saved when one of the pairs cannot be accepted."""
    lock_library(db)
    candidates = _load_candidates(db, [pair.candidate_id for pair in pairs])
    copies = [item.other_content_id for item in candidates if item.relation == "same_timeline"]

    if len(copies) != len(set(copies)):
        raise Conflict("Choose one original for each copy.", code="copy_has_several_originals")

    if len(candidates) > 1 and any((item.evidence or {}).get("ambiguous") for item in candidates):
        raise Conflict(
            "One of these copies fits more than one recording. Decide on that one by itself.",
            code="copy_has_several_originals",
        )

    parts: list[Part] = []
    merged: list[UUID] = []

    for pair, candidate in zip(pairs, candidates, strict=True):
        changes = ChangeSet(db)
        changes.set(candidate, state="accepted", decided_at=clock.now())
        original, copy = _names(db, candidate)

        if candidate.relation == "same_timeline":
            _refuse_other_originals(db, candidate, changes)
            _merge_recordings(db, candidate, pair.playthrough_id, changes)
            merged.append(candidate.other_content_id)
            summary = f"“{copy}” is a copy of “{original}”."
        else:
            # An excerpt does not replace the recording: both stay, linked by this decision.
            summary = f"“{copy}” is part of “{original}”."

        parts.append(Part("copy_candidate", candidate.id, copy, summary, changes))

    result = refresh_library(db)
    event = _save(db, "copy.accepted", f"{len(parts)} copies confirmed.", parts, actor)
    saved = Saved(event, conflicting_recordings=result.new_conflicts, changed_files=len(result.entries))

    # Last: queuing holds a lock on the job until the transaction ends.
    for content_id in merged:
        check_alignment(db, content_id, actor=actor)

    return saved


def reject_pairs(db: Session, candidate_ids: Sequence[UUID], *, actor: Actor = OWNER) -> Saved:
    """The files are different recordings. The same pair is not suggested again."""
    lock_library(db)
    parts: list[Part] = []

    for candidate in _load_candidates(db, candidate_ids):
        changes = ChangeSet(db)
        changes.set(candidate, state="rejected", decided_at=clock.now())
        original, copy = _names(db, candidate)
        summary = f"“{copy}” is not a copy of “{original}”."
        parts.append(Part("copy_candidate", candidate.id, copy, summary, changes))

    refresh_library(db)

    return Saved(_save(db, "copy.rejected", f"{len(parts)} possible copies refused.", parts, actor))


def separate(db: Session, content_id: UUID, *, actor: Actor = OWNER) -> Saved:
    """Takes an accepted copy apart again. Its own recording comes back with what belonged to it."""
    lock_library(db)
    rendition = _rendition(db, content_id)

    if rendition.home_recording_id is None:
        raise Conflict("This is the original. Separate the copy instead.", code="is_original")

    recording = db.get_one(Recording, rendition.recording_id)
    home = db.get_one(Recording, rendition.home_recording_id)
    changes = ChangeSet(db)
    changes.set(rendition, recording_id=home.id)
    changes.set(home, merged_into_id=None)
    others = select(Rendition.content_id).where(Rendition.recording_id == recording.id)
    decided = select(CopyCandidate).where(
        CopyCandidate.state == "accepted",
        CopyCandidate.relation == "same_timeline",
        or_(
            (CopyCandidate.content_id == content_id) & CopyCandidate.other_content_id.in_(others),
            (CopyCandidate.other_content_id == content_id) & CopyCandidate.content_id.in_(others),
        ),
    )

    for candidate in db.scalars(decided):
        changes.set(candidate, state="rejected", decided_at=clock.now())

    refresh_library(db)
    label = recording_label(db, home)
    event = save_event(
        db,
        actor=actor,
        action="copy.separated",
        target_type="recording",
        target_id=home.id,
        target_label=label,
        summary=f"“{label}” is a recording of its own again.",
        changes=changes,
    )

    return Saved(event.id)


def confirm_alignment(db: Session, content_id: UUID, offset_ms: int, *, actor: Actor = OWNER) -> Saved:
    """The owner says that both versions run together, with this shift."""
    lock_library(db)
    rendition = _rendition(db, content_id)

    if rendition.home_recording_id is None:
        raise Conflict("This is the original: the copies are compared with it.", code="is_original")

    label = recording_label(db, db.get_one(Recording, rendition.recording_id))
    changes = ChangeSet(db)
    changes.set(
        rendition,
        alignment="verified",
        offset_ms=offset_ms,
        evidence={"checked_by": "owner", "reason": "You confirmed that both versions run together."},
    )
    event = save_event(
        db,
        actor=actor,
        action="copy.alignment_confirmed",
        target_type="rendition",
        target_id=rendition.id,
        target_label=label,
        summary=f"The versions of “{label}” run together, {offset_ms} ms apart.",
        changes=changes,
    )

    return Saved(event.id)


# ---------------------------------------------------------------- the check


def check_alignment(db: Session, content_id: UUID, *, actor: Actor) -> UUID:
    """Queues the comparison of this copy with the original. Call it last in the transaction."""
    rendition = _rendition(db, content_id)

    if rendition.home_recording_id is None:
        raise Conflict("This is the original: the copies are compared with it.", code="is_original")

    source_id = db.scalar(select(Entry.source_id).where(Entry.content_id == content_id).limit(1))

    return enqueue(
        db,
        ALIGNMENT_JOB,
        AlignmentPayload(content_id=content_id),
        dedupe_key=str(content_id),
        requested_by=actor,
        source_id=source_id,
        target_type="content",
        target_id=str(content_id),
    ).id


def run_alignment_check(context: JobContext, payload: AlignmentPayload) -> dict[str, object]:
    with context.db() as db:
        rendition = _rendition(db, payload.content_id)

        if rendition.home_recording_id is None or _checked_by_owner(rendition):
            return {"verdict": "not_needed"}

        recording_id = rendition.recording_id
        original_id = _original_content(db, recording_id)
        durations = [_duration(db, content_id) for content_id in (original_id, payload.content_id)]

        try:
            paths = [open_content(db, item).local_path() for item in (original_id, payload.content_id)]
        except ContentUnavailable as error:
            reason = NOT_CHECKED.get(error.reason, "Not checked: the file cannot be read now.")
            result = AlignmentResult("unverified", reason)
            _save_alignment(db, rendition, result)
            return {"verdict": result.verdict, "reason": error.reason}

    # Outside a transaction: reading frames from a share can take minutes.
    known = [duration for duration in durations if duration is not None]

    if len(known) == 2:
        result = compare(frame_reader(paths[0]), frame_reader(paths[1]), min(known), context.check_stop)
    else:
        result = AlignmentResult("unverified", "Not checked: the length of a file is unknown.")

    with context.db() as db:
        lock_library(db)
        rendition = _rendition(db, payload.content_id)

        # The owner may have separated the pair or confirmed the shift in the meantime.
        if rendition.recording_id == recording_id and not _checked_by_owner(rendition):
            _save_alignment(db, rendition, result)

    return {"verdict": result.verdict, "offset_ms": result.offset_ms}


def _save_alignment(db: Session, rendition: Rendition, result: AlignmentResult) -> None:
    rendition.alignment = result.verdict
    rendition.offset_ms = result.offset_ms
    rendition.evidence = {"checked_by": "app", "reason": result.reason}
    db.flush()


def _checked_by_owner(rendition: Rendition) -> bool:
    return rendition.alignment == "verified" and (rendition.evidence or {}).get("checked_by") == "owner"


def _original_content(db: Session, recording_id: UUID) -> UUID:
    return db.scalars(
        select(Rendition.content_id)
        .where(Rendition.recording_id == recording_id, Rendition.home_recording_id.is_(None))
        .limit(1)
    ).one()


def _duration(db: Session, content_id: UUID) -> int | None:
    return db.scalar(select(MediaProbe.duration_ms).where(MediaProbe.content_id == content_id))


# ---------------------------------------------------------------- helpers


def _load_candidates(db: Session, candidate_ids: Sequence[UUID]) -> list[CopyCandidate]:
    if not candidate_ids or len(candidate_ids) > MAX_BULK_ITEMS:
        raise Conflict(f"Choose 1 to {MAX_BULK_ITEMS} pairs.", code="too_many_items")

    found = {
        candidate.id: candidate
        for candidate in db.scalars(select(CopyCandidate).where(CopyCandidate.id.in_(candidate_ids)))
    }

    if len(found) != len(candidate_ids):
        raise NotFound("One of these pairs does not exist any more.", code="pair_not_found")

    if any(candidate.state != "suggested" for candidate in found.values()):
        raise Conflict("One of these pairs was decided already.", code="already_decided")

    return [found[candidate_id] for candidate_id in candidate_ids]


def _refuse_other_originals(db: Session, accepted: CopyCandidate, changes: ChangeSet) -> None:
    others = select(CopyCandidate).where(
        CopyCandidate.other_content_id == accepted.other_content_id,
        CopyCandidate.relation == "same_timeline",
        CopyCandidate.state == "suggested",
        CopyCandidate.id != accepted.id,
    )

    for other in db.scalars(others):
        changes.set(other, state="rejected", decided_at=clock.now())


def _merge_recordings(
    db: Session, candidate: CopyCandidate, chosen_playthrough_id: UUID | None, changes: ChangeSet
) -> None:
    original = db.get_one(Recording, _rendition(db, candidate.content_id).recording_id)
    copy = db.get_one(Recording, _rendition(db, candidate.other_content_id).recording_id)

    if original is copy:
        return

    _settle_playthrough(db, original, copy, chosen_playthrough_id, changes)

    # What the owner wrote on the copy is not lost when the original has nothing of its own.
    if original.recorded_origin != "owner" and copy.recorded_origin == "owner":
        changes.set(
            original,
            recorded_local=copy.recorded_local,
            recorded_precision=copy.recorded_precision,
            recorded_origin="owner",
        )

    if original.title is None and copy.title is not None:
        changes.set(original, title=copy.title)

    for rendition in db.scalars(select(Rendition).where(Rendition.recording_id == copy.id)):
        changes.set(rendition, recording_id=original.id)

    changes.set(copy, merged_into_id=original.id)


def _settle_playthrough(
    db: Session, original: Recording, copy: Recording, chosen_id: UUID | None, changes: ChangeSet
) -> None:
    options = {item for item in (original.playthrough_id, copy.playthrough_id) if item is not None}

    if len(options) > 1 and chosen_id not in options:
        titles = sorted(db.scalars(select(Playthrough.title).where(Playthrough.id.in_(options))))
        names = " and ".join(f"“{title}”" for title in titles)
        raise Conflict(
            f"These files are in two playthroughs, {names}. Choose which one to keep.",
            code="choose_playthrough",
        )

    kept_id = chosen_id if len(options) > 1 else next(iter(options), None)
    keeper = original if original.playthrough_id == kept_id else copy

    changes.set(
        original,
        playthrough_id=kept_id,
        playthrough_origin=keeper.playthrough_origin,
        position=keeper.position,
    )


def _names(db: Session, candidate: CopyCandidate) -> tuple[str, str]:
    names = dict(
        db.execute(
            select(Entry.content_id, Entry.name)
            .where(Entry.content_id.in_([candidate.content_id, candidate.other_content_id]))
            .order_by(Entry.id.desc())
        ).all()
    )

    return names.get(candidate.content_id, "Recording"), names.get(candidate.other_content_id, "Recording")


def _rendition(db: Session, content_id: UUID) -> Rendition:
    rendition = db.scalars(
        select(Rendition).where(Rendition.content_id == content_id).execution_options(populate_existing=True)
    ).one_or_none()

    if rendition is None:
        raise NotFound("This video is not in the library.", code="video_not_found")

    return rendition


def _save(db: Session, action: str, summary: str, parts: list[Part], actor: Actor) -> UUID:
    return save_event(
        db,
        actor=actor,
        action=action,
        target_type="library",
        target_id=None,
        target_label=None,
        summary=summary,
        parts=parts,
    ).id
