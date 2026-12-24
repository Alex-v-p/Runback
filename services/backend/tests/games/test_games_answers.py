"""Confirmed or chosen, and what the history keeps of a decision about games."""

from datetime import datetime
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER, record
from runback.core import clock
from runback.games.decisions import (
    CorrectionTarget,
    GameChoice,
    ReviewItem,
    correct_game,
    decide_alias,
    refuse_candidate,
    review_recordings,
)
from runback.games.models import GameAlias, GameRule
from runback.games.pairs import AcceptedPair, accept_pairs, reject_pairs
from runback.games.playthroughs import clear_recording_date, set_recording_date
from runback.sources.models import NewFile
from tests.games.library import Library, undo


@pytest.fixture
def library(db: Session) -> Library:
    return Library(db)


def rule_of(db: Session, saved) -> GameRule:
    return db.get_one(GameRule, saved.rule_ids[0])


def event_of(db: Session, saved) -> ActivityEvent:
    return db.get_one(ActivityEvent, saved.event_id)


def test_the_server_tells_a_confirmed_game_from_a_chosen_one(library: Library, db: Session):
    first, second = library.file("2024/Hades/a.mp4"), library.file("2024/Hades/b.mp4")
    library.file("2024/Celeste/c.mp4")
    library.refresh()
    hades, celeste = library.game("Hades"), library.game("Celeste")

    def choose(scope, item_id: UUID, game_id: UUID) -> str:
        saved = correct_game(
            db, CorrectionTarget(scope, (item_id,)), GameChoice(game_id=game_id), actor=OWNER
        )
        return rule_of(db, saved).answer

    assert choose("recording", library.recording(first).id, hades.id) == "confirmed"
    assert choose("entry", second.id, celeste.id) == "chosen"
    # The suggestion again, but a rule of the owner counted for the file.
    assert choose("entry", second.id, hades.id) == "chosen"
    # For a folder it is a rule, whatever was suggested.
    assert choose("folder", library.folder("2024/Hades").id, hades.id) == "chosen"


def test_a_game_that_was_only_possible_can_be_confirmed(library: Library, db: Session):
    library.file("2024/Terraria/a.mp4")
    loose = library.file("terraria evening clip.mkv")
    library.refresh()
    assert library.candidates(loose) == ["Terraria"]

    review_recordings(
        db,
        [ReviewItem(library.recording(loose).id, GameChoice(game_id=library.game("Terraria").id))],
        actor=OWNER,
    )

    assert db.scalars(select(GameRule.answer)).all() == ["confirmed"]


def test_an_event_tells_the_game_of_before_and_after(library: Library, db: Session):
    video = library.file("2024/Hades/a.mp4")
    library.file("2024/Celeste/c.mp4")
    library.refresh()
    hades, celeste = library.game("Hades"), library.game("Celeste")

    saved = correct_game(
        db,
        CorrectionTarget("folder", (library.folder("2024/Hades").id,)),
        GameChoice(game_id=celeste.id),
        actor=OWNER,
    )
    event = event_of(db, saved)

    assert event.context and event.facts
    assert event.context["earlier_games"] == [{"id": str(hades.id), "name": "Hades"}]
    assert event.facts["earlier_game_of_files"] == {str(video.id): str(hades.id)}
    assert event.facts["earlier_games"][0]["count"] == event.facts["changed"] == 1


@pytest.mark.parametrize(
    ("value", "precision", "answer"),
    [
        (datetime(2024, 3, 14, 20, 11, 3), "second", "confirmed"),
        (datetime(2024, 3, 14, 20, 11), "minute", "confirmed"),
        (datetime(2024, 3, 14), "day", "confirmed"),
        (datetime(2024, 1, 1), "year", "confirmed"),
        (datetime(2024, 3, 1), "month", "chosen"),
        (datetime(2024, 3, 15), "day", "chosen"),
        (None, None, "chosen"),
    ],
)
def test_a_date_that_was_found_is_confirmed(library: Library, db: Session, value, precision, answer):
    video = library.file("2024/Hades/2024-03-14 20-11-03.mp4")
    library.refresh()
    recording = library.recording(video)

    set_recording_date(db, recording.id, value, precision, actor=OWNER)

    assert recording.date_answer == answer
    assert recording.date_answered_at is not None

    clear_recording_date(db, recording.id, actor=OWNER)
    db.refresh(recording)
    assert recording.date_answer is None


def test_undo_of_a_date_also_brings_back_which_answer_it_was(library: Library, db: Session):
    video = library.file("2024/Hades/2024-03-14 20-11-03.mp4")
    library.refresh()
    recording = library.recording(video)
    set_recording_date(db, recording.id, datetime(2024, 3, 14), "day", actor=OWNER)
    answered_at = recording.date_answered_at
    changed = set_recording_date(db, recording.id, datetime(2020, 1, 1), "day", actor=OWNER)
    assert recording.date_answer == "chosen"

    undo(db, changed.event_id)
    db.refresh(recording)

    assert (recording.date_answer, recording.date_answered_at) == ("confirmed", answered_at)


def test_undo_of_a_first_date_leaves_no_answer(library: Library, db: Session):
    video = library.file("2024/Hades/2024-03-14 20-11-03.mp4")
    library.refresh()
    recording = library.recording(video)

    # Confirmed, and another date.
    for value in (datetime(2024, 3, 14), datetime(2020, 1, 1)):
        saved = set_recording_date(db, recording.id, value, "day", actor=OWNER)
        changes = event_of(db, saved).changes or {}
        assert [changes[name]["before"] for name in ("date_answer", "date_answered_at")] == [None, None]

        undo(db, saved.event_id)
        db.refresh(recording)

        assert recording.recorded_origin != "owner"
        assert (recording.date_answer, recording.date_answered_at) == (None, None)


@pytest.mark.parametrize(
    ("value", "answer"), [(datetime(2024, 3, 14), "confirmed"), (datetime(2020, 1, 1), "chosen")]
)
def test_undo_of_back_to_automatic_brings_the_answer_back(library: Library, db: Session, value, answer):
    video = library.file("2024/Hades/2024-03-14 20-11-03.mp4")
    library.refresh()
    recording = library.recording(video)
    set_recording_date(db, recording.id, value, "day", actor=OWNER)
    answered_at = recording.date_answered_at
    cleared = clear_recording_date(db, recording.id, actor=OWNER)
    db.refresh(recording)
    assert (recording.date_answer, recording.date_answered_at) == (None, None)

    undo(db, cleared.event_id)
    db.refresh(recording)

    assert (recording.recorded_local, recording.recorded_origin) == (value, "owner")
    assert (recording.date_answer, recording.date_answered_at) == (answer, answered_at)


def date_event(db: Session, recording_id: UUID, action: str, changes: dict) -> UUID:
    """As it was written before: with a wrong answer of then, or without any."""
    event = record(
        db,
        actor=OWNER,
        action=action,
        target_type="recording",
        target_id=recording_id,
        summary="Date",
        changes=changes,
        source="library",
    )

    return event.id


def test_older_events_about_a_date_can_be_undone(library: Library, db: Session):
    video = library.file("2024/Hades/2024-03-14 20-11-03.mp4")
    library.refresh()
    recording = library.recording(video)
    set_recording_date(db, recording.id, datetime(2024, 3, 14), "day", actor=OWNER)
    answered_at = recording.date_answered_at
    assert answered_at is not None
    own = {"local": "2024-03-14T00:00:00", "precision": "day"}
    wrong = date_event(
        db,
        recording.id,
        "recording.date_set",
        {
            "own_date": {"before": None, "after": own},
            "date_answer": {"before": "chosen", "after": "confirmed"},
        },
    )

    undo(db, wrong)
    db.refresh(recording)
    assert (recording.date_answer, recording.date_answered_at) == (None, None)

    without = date_event(
        db, recording.id, "recording.date_cleared", {"own_date": {"before": own, "after": None}}
    )
    undo(db, without)
    db.refresh(recording)
    assert (recording.recorded_origin, recording.date_answer) == ("owner", "chosen")


def test_joining_and_its_undo_carry_the_answer_about_the_date(library: Library, db: Session):
    original = library.file("2024/Hades/a.mp4", seconds=60)
    copy = library.file("2024/Hades/Mobile/a.mp4", seconds=60)
    library.refresh()
    kept, joined = library.recording(original), library.recording(copy)
    set_recording_date(db, joined.id, datetime(2024, 3, 14), "day", actor=OWNER)
    joined.date_answer = "confirmed"
    db.flush()
    answered_at = joined.date_answered_at
    [pair_id] = library.candidate_ids()

    accepted = accept_pairs(db, [AcceptedPair(pair_id)])
    shown = library.recording(original)
    assert (shown.date_answer, shown.date_answered_at) == ("confirmed", answered_at)

    undo(db, accepted.event_id)

    for recording in (kept, joined):
        db.refresh(recording)

    dated, plain = (joined, kept) if joined.recorded_origin == "owner" else (kept, joined)
    assert (dated.date_answer, dated.date_answered_at) == ("confirmed", answered_at)
    assert (plain.date_answer, plain.date_answered_at) == (None, None)


def test_the_no_of_the_owner_is_a_refusal_that_can_be_undone(library: Library, db: Session):
    library.file("2024/Hades/a.mp4", seconds=60)
    library.file("2024/Hades/Mobile/a.mp4", seconds=60)
    library.file("2024/BeatSaber/a.mp4")
    library.file("2024/Beat Saber/b.mp4")
    loose = library.file("hades run.mp4")
    library.refresh()
    [pair_id] = library.candidate_ids()
    alias_id = db.scalars(select(GameAlias.id)).one()
    refusals = [
        reject_pairs(db, [pair_id]),
        decide_alias(db, alias_id, accept=False, actor=OWNER),
        refuse_candidate(
            db, library.recording(loose).id, game_id=library.game("Hades").id, title="Hades", actor=OWNER
        ),
    ]

    for saved in refusals:
        assert event_of(db, saved).outcome == "rejected"

    for saved in reversed(refusals):
        undo(db, saved.event_id)

    assert library.candidates(loose) == ["Hades"]
    assert library.candidate_ids() == [pair_id]


def test_a_joined_pair_keeps_what_the_owner_said_it_is(library: Library, db: Session):
    library.file("2024/Hades/a.mp4", seconds=60)
    library.file("2024/Hades/Mobile/a.mp4", seconds=60)
    library.refresh()
    [pair_id] = library.candidate_ids()
    saved = accept_pairs(db, [AcceptedPair(pair_id)])
    facts = event_of(db, saved).facts or {}

    assert (facts["original"]["name"], facts["copy"]["name"]) == ("a.mp4", "a.mp4")
    assert facts["relation"] == "same_timeline"


def test_an_answer_to_a_new_file_is_marked(library: Library, db: Session):
    new, known = library.file("2024/Hades/new.mp4"), library.file("2024/Hades/known.mp4")
    library.refresh()
    db.add(NewFile(entry_id=new.id, content_id=new.content_id))
    db.add(NewFile(entry_id=known.id, content_id=known.content_id, answered_at=clock.now()))
    db.flush()

    def marks_of(entry_id: UUID) -> list[str] | None:
        saved = correct_game(db, CorrectionTarget("entry", (entry_id,)), GameChoice(), actor=OWNER)
        return event_of(db, saved).marks

    assert marks_of(new.id) == ["new-files"]
    assert marks_of(known.id) is None


def test_a_decision_about_many_long_names_is_not_refused_by_its_history(library: Library, db: Session):
    # As many as one save may hold, with the longest name a file can have.
    videos = [library.file(f"2024/Hades/Run A/{number:03d}{'x' * 248}.mp4") for number in range(500)]
    celeste = library.file("2024/Celeste/c.mp4")
    library.refresh()

    saved = correct_game(
        db,
        # By name, so the folder stays in its game and the recordings leave its playthrough.
        CorrectionTarget("pattern", pattern="xxx"),
        GameChoice(game_id=library.game("Celeste").id),
        actor=OWNER,
    )

    assert library.title(videos[0]) == library.title(celeste)
    parts = db.scalars(select(ActivityEvent).where(ActivityEvent.parent_event_id == saved.event_id))
    [left] = [event for event in parts if "earlier_members" in (event.changes or {})]
    assert left.changes and len(left.changes["earlier_members"]["before"]) == 500
    # The playthrough itself is named, and as many recordings as fit.
    assert left.facts and f"playthrough:{left.target_id}" in left.facts["names"]
    assert 1 < len(left.facts["names"]) < 500
