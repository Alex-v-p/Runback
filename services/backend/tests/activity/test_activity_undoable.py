"""`can_undo` of a page is worked out for all lines at once. It must say what the undo itself would do."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.activity import undo as activity_undo
from runback.activity.lines import present
from runback.activity.models import ActivityEvent
from runback.activity.service import OWNER
from runback.games.decisions import (
    CorrectionTarget,
    GameChoice,
    ReviewItem,
    correct_game,
    rename_game,
    review_recordings,
)
from runback.games.playthroughs import (
    PlaythroughPlan,
    add_to_playthrough,
    organisation_revision,
    rename_recording,
    save_organisation,
)
from tests.games.library import Library, undo


def _compare(db: Session) -> set[bool]:
    """Every event, also the parts, against its own full plan."""
    events = list(db.scalars(select(ActivityEvent)))
    planned = {event.id: activity_undo.plan(db, event, OWNER).available for event in events}
    shown = {line.id: line.can_undo for line in present(db, events)}

    assert {item: shown[item] for item in planned} == planned

    return set(planned.values())


def _organise(library: Library, *plans: PlaythroughPlan):
    game = library.game("Moon Ink")

    return save_organisation(
        library.db,
        game.id,
        revision=organisation_revision(library.db, game.id),
        playthroughs=plans,
        removed_ids=(),
        ungrouped_ids=(),
        actor=OWNER,
    )


def _decide(library: Library) -> list:
    db = library.db
    files = [library.file(f"2024/Moon Ink/take {number}.mp4", seconds=60) for number in range(4)]
    library.refresh()
    recordings = [library.recording(file).id for file in files]
    first = PlaythroughPlan(None, "First", (recordings[0], recordings[1]))
    second = PlaythroughPlan(None, "Second", (recordings[2],))
    saved = [_organise(library, first, second)]
    playthrough = library.recording(files[0]).playthrough_id
    assert playthrough is not None
    saved.append(add_to_playthrough(db, playthrough, [recordings[3]], move=False, actor=OWNER))
    choice = GameChoice(new_title="Mario")
    saved.append(correct_game(db, CorrectionTarget("recording", tuple(recordings[:2])), choice, actor=OWNER))
    saved.append(review_recordings(db, [ReviewItem(recordings[2])], actor=OWNER))
    saved.append(rename_recording(db, recordings[3], "One", actor=OWNER))
    saved.append(rename_recording(db, recordings[3], "Two", actor=OWNER))
    saved.append(rename_game(db, library.game("Mario").id, "Super Mario", actor=OWNER))

    return saved


def test_the_page_and_the_undo_agree(library: Library):
    saved = _decide(library)

    assert _compare(library.db) == {True, False}

    # Undone, put back, and undone in part.
    first_undo = undo(library.db, saved[-1].event_id)
    assert _compare(library.db) == {True, False}
    undo(library.db, saved[-2].event_id)
    undo(library.db, saved[2].event_id)
    assert _compare(library.db) == {True, False}
    assert first_undo.id


def test_sentences_count_what_the_owner_decided(library: Library):
    """Through the real decisions: a recording that leaves its playthrough is not another one that changed."""
    _decide(library)
    titles = [
        line.title
        for line in present(
            library.db,
            list(library.db.scalars(select(ActivityEvent).where(ActivityEvent.parent_event_id.is_(None)))),
        )
    ]

    assert "Changed 2 recordings from Moon Ink to Mario" in titles
    assert "Grouped take 3.mp4 under First" in titles
