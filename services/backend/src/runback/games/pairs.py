"""Copies of a recording: the owner confirms, refuses or separates them, and a job checks the pictures."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypedDict
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import Outcome
from runback.activity.service import OWNER, Actor
from runback.core import clock
from runback.core.db import Json
from runback.core.errors import Conflict, NotFound
from runback.games.alignment import AlignmentResult, compare
from runback.games.changes import (
    OWN_DATE,
    OWN_PLACE,
    ChangeSet,
    Part,
    check_result,
    own_place,
    read_field,
    restore_check,
    save_event,
)
from runback.games.decisions import (
    MAX_BULK_ITEMS,
    Saved,
    recording_label,
    refresh_and_regroup,
    refresh_before_decision,
    resolve_recording,
)
from runback.games.frames import frame_reader
from runback.games.models import CopyCandidate, Playthrough, Recording, Rendition
from runback.games.refresh import lock_library, refresh_library
from runback.jobs.contracts import JobContext
from runback.jobs.service import enqueue
from runback.media.contracts import MediaToolError
from runback.media.service import open_video
from runback.sources.contracts import ContentUnavailable
from runback.sources.models import Entry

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


# What the owner wrote on a copy goes to the original.
MOVED_FIELDS = ("title", OWN_DATE, OWN_PLACE)


class MovedField(TypedDict):
    before: Any
    after: Any


class MergeRecord(TypedDict):
    """What accepting a pair changed; saved in `CopyCandidate.merged`. Ids are text."""

    recording_id: str
    # The recording that became part of it.
    copy_recording_id: str
    # On the first recording, by name.
    fields: dict[str, MovedField]
    # Of the versions that came along: how each compared with the original it had before, by content.
    checks: dict[str, Json]


def accept_pairs(db: Session, pairs: Sequence[AcceptedPair], *, actor: Actor = OWNER) -> Saved:
    """Shows both files as one recording. Nothing is saved when one of the pairs cannot be accepted."""
    known = refresh_before_decision(db)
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
    moved: set[UUID] = set()

    for pair, candidate in _outermost_first(pairs, candidates):
        changes = ChangeSet(db)
        changes.set(candidate, state="accepted", decided_at=clock.now(), answer_relation=candidate.relation)
        original, copy = _names(db, candidate)

        if candidate.relation == "same_timeline":
            _refuse_other_originals(db, candidate, changes)
            moved |= _merge_recordings(db, candidate, pair.playthrough_id, changes)
            summary = f"“{copy}” is a copy of “{original}”."
        else:
            # An excerpt does not replace the recording: both stay, linked by this decision.
            summary = f"“{copy}” is part of “{original}”."

        parts.append(
            Part("copy_candidate", candidate.id, copy, summary, changes, facts=_pair_facts(db, candidate))
        )

    result, left = refresh_and_regroup(db, ChangeSet(db), parts, known=known)
    event = _save(db, "copy.accepted", f"{len(parts)} copies confirmed.", [*parts, *left.parts], actor)
    saved = Saved(
        event,
        conflicting_recordings=result.new_conflicts,
        changed_files=len(result.entries),
        left_playthroughs=left.recording_ids,
    )

    # Last: queuing holds a lock on the job until the transaction ends.
    for content_id in sorted(moved):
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
        facts = _pair_facts(db, candidate)
        parts.append(
            Part("copy_candidate", candidate.id, copy, summary, changes, outcome="rejected", facts=facts)
        )

    refresh_library(db)
    summary = f"{len(parts)} possible copies refused."

    return Saved(_save(db, "copy.rejected", summary, parts, actor, outcome="rejected"))


def separate(db: Session, content_id: UUID, *, actor: Actor = OWNER) -> Saved:
    """Takes an accepted copy apart again. Its own recording comes back with the versions it had, and
    the other one loses what it got from it, unless that changed since.
    """
    known = refresh_before_decision(db)
    rendition = _rendition(db, content_id)

    if rendition.home_recording_id is None:
        raise Conflict("This is the original. Separate the copy instead.", code="is_original")

    recording = db.get_one(Recording, rendition.recording_id)
    home = db.get_one(Recording, rendition.home_recording_id)
    versions = {
        item.content_id: item
        for item in db.scalars(select(Rendition).where(Rendition.recording_id == recording.id))
    }
    pairs = _accepted_pairs(db, versions.keys())
    joining = _joining_pair(db, home.id)
    leaving = _versions_that_leave(rendition, versions, pairs, joining)
    changes = ChangeSet(db)
    changes.set(home, merged_into_id=None)

    # Its own playthrough may have been taken apart while it was shown as a copy.
    if (
        home.playthrough_id is not None
        and db.get_one(Playthrough, home.playthrough_id).removed_at is not None
    ):
        changes.set(home, **{OWN_PLACE: None})

    if joining is not None:
        _take_back(db, joining, changes)

    earlier_checks: dict[str, Json] = (joining.merged or {}).get("checks", {}) if joining else {}

    for item in leaving:
        changes.set(versions[item], recording_id=home.id)
        restore_check(versions[item], earlier_checks.get(str(item)))

    for item, version in versions.items():
        _keep_with(db, version, home if item in leaving else recording, changes)

    for pair in pairs:
        is_split = (pair.content_id in leaving) != (pair.other_content_id in leaving)

        # A pair without a record joined nothing by itself, so it may go when it no longer holds.
        if pair is joining or (is_split and pair.merged is None):
            changes.set(pair, state="rejected", decided_at=clock.now())

    result, left = refresh_and_regroup(db, changes, known=known)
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
        parts=left.parts,
    )
    unchecked = [
        item
        for item in sorted(leaving)
        if versions[item].home_recording_id is not None and versions[item].evidence is None
    ]

    # Last: queuing holds a lock on the job until the transaction ends.
    for item in unchecked:
        check_alignment(db, item, actor=actor)

    return Saved(event.id, conflicting_recordings=result.new_conflicts, left_playthroughs=left.recording_ids)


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

        try:
            videos = [open_video(db, item) for item in (original_id, payload.content_id)]
        except ContentUnavailable as error:
            reason = NOT_CHECKED.get(error.reason, "Not checked: the file cannot be read now.")
            result = AlignmentResult("unverified", reason)
            _save_alignment(db, rendition, result, compared=False)
            return {"verdict": result.verdict, "reason": error.reason}
        except MediaToolError as error:
            result = AlignmentResult("unverified", f"Not checked: {error.detail}")
            _save_alignment(db, rendition, result, compared=False)
            return {"verdict": result.verdict, "reason": error.code}

    # Outside a transaction: reading frames from a share can take minutes.
    known = [video.duration_ms for video in videos if video.duration_ms is not None]
    compared = len(known) == 2

    if compared:
        original, copy = (frame_reader(video, context.scratch_dir, context.check_stop) for video in videos)
        result = compare(original, copy, min(known), context.check_stop)
    else:
        result = AlignmentResult("unverified", "Not checked: the length of a file is unknown.")

    with context.db() as db:
        lock_library(db)
        rendition = _rendition(db, payload.content_id)

        # The owner may have separated the pair or confirmed the shift in the meantime.
        if rendition.recording_id == recording_id and not _checked_by_owner(rendition):
            _save_alignment(db, rendition, result, compared=compared)

    return {"verdict": result.verdict, "offset_ms": result.offset_ms}


def _save_alignment(db: Session, rendition: Rendition, result: AlignmentResult, *, compared: bool) -> None:
    """A result is about these bytes, so it stays true when a later check cannot read them well."""
    has_verdict = rendition.alignment != "unverified"
    was_compared = (rendition.evidence or {}).get("compared", False)

    if result.verdict == "unverified" and (has_verdict or (was_compared and not compared)):
        return

    rendition.alignment = result.verdict
    rendition.offset_ms = result.offset_ms
    rendition.evidence = {"checked_by": "app", "reason": result.reason, "compared": compared}
    db.flush()


def _checked_by_owner(rendition: Rendition) -> bool:
    return rendition.alignment == "verified" and (rendition.evidence or {}).get("checked_by") == "owner"


def _original_content(db: Session, recording_id: UUID) -> UUID:
    return db.scalars(
        select(Rendition.content_id)
        .where(Rendition.recording_id == recording_id, Rendition.home_recording_id.is_(None))
        .limit(1)
    ).one()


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


def _outermost_first(
    pairs: Sequence[AcceptedPair], candidates: Sequence[CopyCandidate]
) -> list[tuple[AcceptedPair, CopyCandidate]]:
    """A copy of a copy comes after the pair of its original. Every version then moves only once, to the
    recording that stays, and undo finds each part as it left it.
    """
    original_of = {
        candidate.other_content_id: candidate.content_id
        for candidate in candidates
        if candidate.relation == "same_timeline"
    }

    def depth(item: tuple[AcceptedPair, CopyCandidate]) -> int:
        content_id = item[1].content_id
        steps = 0

        # The limit is for pairs that go round in a circle.
        while content_id in original_of and steps < len(original_of):
            content_id = original_of[content_id]
            steps += 1

        return steps

    return sorted(zip(pairs, candidates, strict=True), key=depth)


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
) -> set[UUID]:
    """Returns the contents that moved to another recording."""
    original = db.get_one(Recording, _rendition(db, candidate.content_id).recording_id)
    copy = db.get_one(Recording, _rendition(db, candidate.other_content_id).recording_id)

    if original is copy:
        candidate.merged = None
        return set()

    before = {name: read_field(original, name) for name in MOVED_FIELDS}
    _settle_playthrough(db, original, copy, chosen_playthrough_id, changes)

    # What the owner wrote on the copy is not lost when the original has nothing of its own.
    if read_field(original, OWN_DATE) is None and read_field(copy, OWN_DATE) is not None:
        changes.set(
            original,
            **{OWN_DATE: read_field(copy, OWN_DATE)},
            date_answer=copy.date_answer,
            date_answered_at=copy.date_answered_at,
        )

    if original.title is None:
        changes.set(original, title=copy.title)

    versions = db.scalars(select(Rendition).where(Rendition.recording_id == copy.id)).all()
    record = MergeRecord(
        recording_id=str(original.id),
        copy_recording_id=str(copy.id),
        fields={
            name: MovedField(before=before[name], after=after)
            for name in MOVED_FIELDS
            if (after := read_field(original, name)) != before[name]
        },
        checks={
            str(version.content_id): result
            for version in versions
            if (result := check_result(version)) is not None
        },
    )
    # Not in the change set: it only counts while the pair is accepted.
    candidate.merged = dict(record)

    for version in versions:
        changes.set(version, recording_id=original.id)

    changes.set(copy, merged_into_id=original.id)

    return {version.content_id for version in versions}


def _settle_playthrough(
    db: Session, original: Recording, copy: Recording, chosen_id: UUID | None, changes: ChangeSet
) -> None:
    options = {item for item in (original.playthrough_id, copy.playthrough_id) if item is not None}

    if len(options) > 1:
        if chosen_id not in options:
            titles = sorted(db.scalars(select(Playthrough.title).where(Playthrough.id.in_(options))))
            names = " and ".join(f"“{title}”" for title in titles)
            raise Conflict(
                f"These files are in two playthroughs, {names}. Choose which one to keep.",
                code="choose_playthrough",
            )

        keeper = original if original.playthrough_id == chosen_id else copy
        changes.set(original, **{OWN_PLACE: own_place(chosen_id, keeper.position)})
        changes.set(db.get_one(Playthrough, chosen_id), origin="owner")
        return

    # Taken out of a playthrough by the owner, or never in one.
    original_has_none = original.playthrough_id is None
    only_copy_is_placed = copy.playthrough_origin == "owner" and original.playthrough_origin != "owner"

    if copy.playthrough_id is not None and (original_has_none or only_copy_is_placed):
        changes.set(original, **{OWN_PLACE: read_field(copy, OWN_PLACE)})


# ---------------------------------------------------------------- taking copies apart


def _accepted_pairs(db: Session, content_ids: Collection[UUID]) -> list[CopyCandidate]:
    query = select(CopyCandidate).where(
        CopyCandidate.state == "accepted",
        CopyCandidate.relation == "same_timeline",
        CopyCandidate.content_id.in_(content_ids),
        CopyCandidate.other_content_id.in_(content_ids),
    )

    return list(db.scalars(query.order_by(CopyCandidate.id)))


def _joining_pair(db: Session, recording_id: UUID) -> CopyCandidate | None:
    """The accepted pair that made this recording part of another one."""
    return db.scalars(
        select(CopyCandidate)
        .where(
            CopyCandidate.state == "accepted",
            CopyCandidate.merged["copy_recording_id"].astext == str(recording_id),
        )
        .order_by(CopyCandidate.decided_at.desc())
        .limit(1)
    ).one_or_none()


def _versions_that_leave(
    separated: Rendition,
    versions: Mapping[UUID, Rendition],
    pairs: Sequence[CopyCandidate],
    joining: CopyCandidate | None,
) -> set[UUID]:
    """The separated copy with everything the owner linked to the recording through it."""
    leaving = {separated.content_id}
    linked = [{pair.content_id, pair.other_content_id} for pair in pairs if pair is not joining]
    grew = joining is not None

    while grew:
        size = len(leaving)

        for contents in linked:
            if contents & leaving:
                leaving |= contents

        grew = len(leaving) > size

    # The original of what stays cannot go along; then only the copy itself leaves.
    if any(versions[item].home_recording_id is None for item in leaving):
        return {separated.content_id}

    return leaving


def _take_back(db: Session, pair: CopyCandidate, changes: ChangeSet) -> dict[str, Any]:
    """Undoes what a recording got from its copy, also where that went on to a further recording.
    Returns the values that were taken back, by field.
    """
    taken: dict[str, Any] = {}

    for name, moved in (pair.merged or {})["fields"].items():
        step: CopyCandidate | None = pair

        while step is not None:
            record: Json = step.merged or {}
            present = db.get_one(Recording, UUID(record["recording_id"]))
            here = record["fields"].get(name)

            if here is None or not _is_same(name, here["after"], moved["after"]):
                break

            if not _is_same(name, read_field(present, name), moved["after"]):
                break

            changes.set(present, **{name: here["before"]})
            taken[name] = moved["after"]
            step = _joining_pair(db, present.id)

    return taken


def _is_same(name: str, first: Any, second: Any) -> bool:
    """A new order within the playthrough does not make it another playthrough."""
    if name == OWN_PLACE and first is not None and second is not None:
        return bool(first["playthrough_id"] == second["playthrough_id"])

    return bool(first == second)


def _keep_with(db: Session, version: Rendition, recording: Recording, changes: ChangeSet) -> None:
    """The version's own recording must lead to the one that shows it now, whatever it was joined to."""
    if version.home_recording_id is None or resolve_recording(db, version.home_recording_id) is recording:
        return

    changes.set(db.get_one(Recording, version.home_recording_id), merged_into_id=recording.id)
    pair = _joining_pair(db, version.home_recording_id)

    if pair is None:
        return

    # What the owner wrote on this version goes along with it.
    fields: dict[str, MovedField] = {}

    for name, value in _take_back(db, pair, changes).items():
        if read_field(recording, name) is None:
            changes.set(recording, **{name: value})
            fields[name] = MovedField(before=None, after=value)

    record = MergeRecord(
        recording_id=str(recording.id),
        copy_recording_id=str(version.home_recording_id),
        fields=fields,
        checks={},
    )
    changes.set(pair, merged=dict(record))


# ---------------------------------------------------------------- texts and saving


def _names(db: Session, candidate: CopyCandidate) -> tuple[str, str]:
    names = dict(
        db.execute(
            select(Entry.content_id, Entry.name)
            .where(Entry.content_id.in_([candidate.content_id, candidate.other_content_id]))
            .order_by(Entry.id.desc())
        ).all()
    )

    return names.get(candidate.content_id, "Recording"), names.get(candidate.other_content_id, "Recording")


def _pair_facts(db: Session, candidate: CopyCandidate) -> Json:
    """The other file of the pair: the event itself is about the copy."""
    original, copy = _names(db, candidate)

    return {
        "relation": candidate.relation,
        "original": {"content_id": str(candidate.content_id), "name": original},
        "copy": {"content_id": str(candidate.other_content_id), "name": copy},
    }


def _rendition(db: Session, content_id: UUID) -> Rendition:
    rendition = db.scalars(
        select(Rendition).where(Rendition.content_id == content_id).execution_options(populate_existing=True)
    ).one_or_none()

    if rendition is None:
        raise NotFound("This video is not in the library.", code="video_not_found")

    return rendition


def _save(
    db: Session,
    action: str,
    summary: str,
    parts: list[Part],
    actor: Actor,
    *,
    outcome: Outcome = "succeeded",
) -> UUID:
    return save_event(
        db,
        actor=actor,
        action=action,
        target_type="library",
        target_id=None,
        target_label=None,
        summary=summary,
        parts=parts,
        outcome=outcome,
    ).id
