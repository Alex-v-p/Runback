"""Every sentence is a promise that it happened: one table of actions, outcomes, numbers and old events.

The lines are made as the page gets them, from events in the database. An expected title of None means that
the saved summary must show, because the event doesn't say enough.
"""

import ast
import re
from pathlib import Path
from typing import Any, get_args
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from runback.activity.lines import present
from runback.activity.models import ActivityEvent, Outcome
from runback.activity.words import ACTIONS, RETIRED_ACTIONS

SOURCE = Path(__file__).resolve().parents[2] / "src" / "runback"
SUMMARY = "What was saved then."

P1, P2 = (str(uuid4()) for _ in range(2))
MARIO = {"id": "m", "name": "Mario"}
ZELDA = {"id": "z", "name": "Zelda"}
CLIP = {"id": "c", "name": "clip.mp4"}
RUN = {"id": P1, "name": "Main run"}
NAMES = {f"playthrough:{P1}": "Main run", f"playthrough:{P2}": "Side run"}


def event(action: str, outcome: str = "succeeded", **values: Any) -> dict[str, Any]:
    return {
        "actor_type": "owner",
        "action": action,
        "outcome": outcome,
        "target_type": "entry",
        "target_id": str(uuid4()),
        "summary": SUMMARY,
        "source": "web",
        **values,
    }


def place(playthrough: str | None, position: int | None = 0) -> dict[str, Any]:
    return {"playthrough_id": playthrough, "position": position}


def choice(
    number: int = 1, *earlier: dict[str, Any], scope: str = "recording", **facts: Any
) -> dict[str, Any]:
    """The part of a corrected game that holds the owner's choice."""
    return {
        "target_type": "recording" if scope == "recording" else "entry",
        "target_label": "clip.mp4" if scope != "folder" else "Winter",
        "context": {"game": MARIO} | ({"file": CLIP} if scope != "folder" else {}),
        "changes": {f"game_rule:{uuid4()}.active": {"before": False, "after": True}},
        "facts": {
            "scope": scope,
            "answer": "chosen",
            "changed": number,
            "earlier_games": [{**game, "count": 1} for game in earlier],
            **facts,
        },
    }


# A recording that left its playthrough because of its new game.
LEFT = {
    "target_type": "recording",
    "target_label": "clip.mp4",
    "changes": {"own_place": {"before": place(P1), "after": None}},
    "facts": {"names": NAMES},
}
PAIR: dict[str, Any] = {
    "target_type": "copy_candidate",
    "facts": {"relation": "same_timeline", "original": {"name": "o.mkv"}, "copy": {"name": "c.mp4"}},
}
PIECE = {**PAIR, "facts": {**PAIR["facts"], "relation": "part"}}


def added(before: str | None, *, suggested: str | None = None) -> dict[str, Any]:
    changes: dict[str, Any] = {
        "own_place": {"before": place(before) if before else None, "after": place(P1, 5)}
    }

    if suggested:
        changes["earlier_playthrough"] = {"before": suggested, "after": None}

    return {
        "target_type": "recording",
        "target_label": "clip.mp4",
        "changes": changes,
        "facts": {"names": NAMES},
        "context": {"file": CLIP, "game": MARIO},
    }


def moved(old: str, new: str, **changes: Any) -> dict[str, Any]:
    return event(
        "file.moved",
        target_label=new.rpartition("/")[2],
        changes={"path": {"before": old, "after": new}, **changes},
    )


def health(before: str, after: str) -> dict[str, Any]:
    return {"health": {"before": before, "after": after}}


HERE = {"source_id": {"before": "s", "after": "s"}}
NOTE_ON_FOLDER = {"folder": {"name": "Winter", "path": "2024/Winter"}, "game": MARIO}
OLD_CARRY: dict[str, Any] = {"moved": {"moments": [], "notes": [], "pages": [], "position": None}}

type Row = tuple[str, dict[str, Any], list[dict[str, Any]], str | None, str | None]

TABLE: list[Row] = [
    # ---------------------------------------------------------------- access
    ("sign-in", event("auth.sign_in", device_label="Firefox"), [], "Signed in on Firefox", None),
    ("refused sign-in", event("auth.sign_in", "failed"), [], "Wrong password", None),
    ("old refused sign-in", event("auth.sign_in", "rejected"), [], "Wrong password", None),
    ("old refused change", event("auth.password_changed", "rejected"), [], "Wrong current password", None),
    ("old refused code", event("auth.password_reset", "rejected"), [], "Wrong reset code", None),
    ("old refused setup", event("auth.setup", "rejected"), [], "Wrong setup code", None),
    ("password", event("auth.password_changed", facts={"signed_out": []}), [], "Password changed", None),
    (
        "password, one device",
        event("auth.password_changed", facts={"signed_out": [{"name": "Phone"}]}),
        [],
        "Password changed",
        "1 device signed out.",
    ),
    ("old pause", event("auth.attempts_blocked", "rejected"), [], None, None),
    (
        "pause after reset codes",
        event("auth.attempts_blocked", facts={"purpose": "password_reset"}),
        [],
        "Wrong reset codes, too many times",
        None,
    ),
    ("old signed-out device", event("auth.session_ended"), [], None, None),
    # ---------------------------------------------------------------- notes and bookmarks
    (
        "note on a folder",
        event("note.added", target_type="note", target_label="Winter", context=NOTE_ON_FOLDER),
        [],
        "Wrote a note for Winter",
        "Mario. About the folder.",
    ),
    ("old note", event("note.added", target_type="note", target_label="clip.mp4"), [], None, None),
    (
        "note on a playthrough",
        event("note.changed", target_type="note", context={"playthrough": RUN, "game": MARIO}),
        [],
        "Changed your note on Main run",
        "Mario. About the whole playthrough.",
    ),
    (
        "note on a file",
        event("note.removed", target_type="note", context={"file": CLIP, **NOTE_ON_FOLDER}),
        [],
        "Removed your note from clip.mp4",
        "Mario.",
    ),
    ("no bookmarks left", event("bookmarks.removed", changes={"bookmark_ids": []}), [], None, None),
    (
        "two bookmarks, one file unknown",
        event("bookmarks.added", changes={"bookmark_ids": ["a", "b"]}),
        [{"context": {"file": CLIP}}, {}],
        "Added 2 bookmarks",
        None,
    ),
    # ---------------------------------------------------------------- the game of files
    (
        "one recording that also left its playthrough",
        event("game.corrected", target_type="game", target_label="Mario", context={"game": MARIO}),
        [choice(1, ZELDA), LEFT],
        "Changed clip.mp4 from Zelda to Mario",
        None,
    ),
    (
        "two recordings, one had it already",
        event("game.corrected", target_type="game", target_label="Mario"),
        [choice(1, ZELDA), choice(0)],
        "Set the game of 2 recordings to Mario",
        None,
    ),
    (
        "two folders",
        event("game.corrected", target_type="game", target_label="Mario"),
        [choice(40, ZELDA, scope="folder"), choice(40, ZELDA, scope="folder")],
        "Changed 80 files from Zelda to Mario",
        None,
    ),
    (
        "one folder, some without a game",
        event("game.corrected", **choice(340, ZELDA, {"id": None, "name": None}, scope="folder")),
        [],
        "Changed 340 files to Mario",
        "This folder and everything in it.",
    ),
    (
        "a rule that changes nothing",
        event("game.corrected", **choice(0, scope="folder")),
        [],
        "Made a game rule",
        "Mario, for files you add later. This folder and everything in it.",
    ),
    (
        "a yes to the suggestion",
        event("game.corrected", **choice(0, answer="confirmed")),
        [],
        "Confirmed the game of clip.mp4",
        "Mario.",
    ),
    (
        "old correction of two",
        event("game.corrected", target_type="game", target_label="Mario"),
        [
            {"target_type": "entry", "changes": {f"game_rule:{uuid4()}.active": {"before": 0, "after": 1}}},
            {"target_type": "entry", "changes": {f"game_rule:{uuid4()}.active": {"before": 0, "after": 1}}},
            {"target_type": "recording", "changes": {"own_place": {"before": place(P1), "after": None}}},
        ],
        "Set the game of 2 items to Mario",
        None,
    ),
    ("old correction of one", event("game.corrected", target_label="clip.mp4"), [], None, None),
    (
        "one reviewed that left its playthrough",
        event("recordings.reviewed", target_type="library"),
        [{**choice(), "changes": {"reviewed_at": {"before": None, "after": "now"}}}, LEFT],
        "Answered for clip.mp4",
        "Mario.",
    ),
    (
        "reviewed without an answer",
        event("recordings.reviewed", target_type="library"),
        [
            {
                "target_type": "recording",
                "changes": {"reviewed_at": {"before": None, "after": "now"}},
                "facts": {},
            }
        ]
        * 2,
        "Looked at 2 recordings",
        "New recordings.",
    ),
    (
        "a refused possibility for a recording with a game",
        event(
            "game.suggestion_rejected",
            "rejected",
            target_type="recording",
            facts={"refused_game": ZELDA},
            context={"file": CLIP, "recording": CLIP, "game": MARIO},
        ),
        [],
        "Said clip.mp4 isn’t Zelda",
        None,
    ),
    # ---------------------------------------------------------------- playthroughs
    (
        "one added, the members got a number",
        event("playthrough.recordings_added", target_type="game", context={"game": MARIO}),
        [added(None, suggested=P1), added(None, suggested=P1), added(None)],
        "Grouped clip.mp4 under Main run",
        "Mario. It had no playthrough before.",
    ),
    (
        "one added from a suggested playthrough",
        event("playthrough.recordings_added", **added(None, suggested=P2)),
        [],
        "Grouped clip.mp4 under Main run",
        "Mario. Before: Side run.",
    ),
    (
        "two added, one had a playthrough",
        event("playthrough.recordings_added", target_type="game", context={"game": MARIO}),
        [added(P2), added(None)],
        "Grouped 2 recordings under Main run",
        "Mario.",
    ),
    (
        "one renamed",
        event(
            "playthroughs.organised",
            target_type="playthrough",
            target_label="Main run",
            changes={"title": {"before": "First", "after": "Main run"}},
            context={"playthrough": RUN, "game": MARIO},
        ),
        [],
        "Renamed First to Main run",
        "Mario.",
    ),
    (
        "one moved, another renumbered",
        event("playthroughs.organised", target_type="game", target_label="Mario", context={"game": MARIO}),
        [added(P2), added(P1)],
        "Moved clip.mp4 from Side run to Main run",
        "Mario.",
    ),
    (
        "two moved",
        event("playthroughs.organised", target_type="game", target_label="Mario", context={"game": MARIO}),
        [added(P2), added(None)],
        "2 changes to Mario’s playthroughs",
        "Saved together.",
    ),
    (
        "old move",
        event(
            "playthroughs.organised",
            target_type="recording",
            target_label="clip.mp4",
            changes={"own_place": {"before": place(P1), "after": place(P2)}},
        ),
        [],
        None,
        None,
    ),
    # ---------------------------------------------------------------- pairs
    (
        "one pair, a recording left",
        event("copy.accepted", target_type="library"),
        [PAIR, LEFT],
        "Confirmed that o.mkv and c.mp4 are the same recording",
        None,
    ),
    (
        "two pairs",
        event("copy.accepted"),
        [PAIR, PAIR],
        "Confirmed that 2 pairs are the same recording",
        None,
    ),
    ("a pair and a piece", event("copy.accepted"), [PAIR, PIECE], "Confirmed 2 pairs", None),
    ("no piece", event("copy.rejected", "rejected", **PIECE), [], "Said c.mp4 is not a part of o.mkv", None),
    ("old pair", event("copy.rejected", target_type="copy_candidate"), [], None, None),
    (
        "one second earlier",
        event(
            "copy.alignment_confirmed",
            target_type="rendition",
            target_label="clip.mp4",
            changes={"offset_ms": {"before": None, "after": -1000}},
        ),
        [],
        "Said how the versions of clip.mp4 run together",
        "The copy starts 1 second earlier.",
    ),
    # ---------------------------------------------------------------- files on the NAS
    ("renamed", moved("2023/a.mkv", "2023/b.mkv", **HERE), [], "b.mkv was renamed", "Was at 2023/a.mkv."),
    ("moved", moved("2023/a.mkv", "2024/a.mkv"), [], "a.mkv was moved", "Was at 2023/a.mkv."),
    (
        "same folder, source unknown",
        moved("2023/a.mkv", "2023/b.mkv"),
        [],
        "b.mkv was moved or renamed",
        "Was at 2023/a.mkv.",
    ),
    (
        "left behind, before a no had its own outcome",
        event("file.owner_data_carried_over", target_label="clip.mp4", changes=OLD_CARRY),
        [],
        "Left your marks and notes with the earlier version of clip.mp4",
        None,
    ),
    (
        "carried over in part",
        event(
            "file.owner_data_carried_over",
            target_label="clip.mp4",
            changes={"moved": {"moments": ["a"], "notes": []}, "pages_that_stayed": 1},
        ),
        [],
        "Carried your bookmarks over to the new version of clip.mp4",
        "Bookmarks on pages that you marked again stayed with the earlier version.",
    ),
    (
        "a check with new files",
        event(
            "scan.finished",
            target_type="source",
            target_label="NAS",
            changes={"added": 3, "changed": 0, "missing": 1, "moved": 0},
        ),
        [{"action": "file.missing", "context": {"game": MARIO}}],
        "NAS was checked: 3 new, 1 no longer there",
        None,
    ),
    (
        "a check without new files",
        event(
            "scan.finished",
            target_type="source",
            target_label="NAS",
            changes={"added": 0, "changed": 0, "missing": 1, "moved": 0},
        ),
        [{"action": "file.missing", "context": {"game": MARIO}}],
        "NAS was checked: 1 no longer there",
        "From Mario.",
    ),
    (
        "empty, not away",
        event("source.unavailable", "pending", target_label="NAS", changes=health("healthy", "unverified")),
        [],
        "NAS looks empty",
        "Names, pictures and notes stay visible.",
    ),
    (
        "old absence",
        event("source.unavailable", "failed", target_label="NAS", changes=health("healthy", "offline")),
        [],
        "NAS can’t be reached",
        "Names, pictures and notes stay visible.",
    ),
    # ---------------------------------------------------------------- work
    (
        "failed check of a source",
        event(
            "work.failed",
            "failed",
            target_type="source",
            facts={"work": "sources.scan"},
            context={"source": {"name": "NAS"}},
        ),
        [],
        "The check of NAS was not finished",
        None,
    ),
    (
        "failed work without a target",
        event("work.failed", "failed", target_type="work", facts={"work": "games.refresh"}),
        [],
        "Couldn’t finish looking for games and playthroughs",
        None,
    ),
    (
        "failed work of an unknown kind",
        event("work.failed", "failed", target_type="work", facts={"work": "new.kind"}),
        [],
        "Couldn’t finish some work",
        None,
    ),
    (
        "failed preview",
        event("work.failed", "failed", facts={"work": "media.preview"}, context={"file": CLIP}),
        [],
        "Couldn’t finish the preview of clip.mp4",
        None,
    ),
    ("demo", event("demo.history_made"), [], "Added a made-up history to the demo library", None),
    # ---------------------------------------------------------------- unknown
    ("unknown action", event("export.finished"), [], None, None),
    ("unknown outcome", event("file.hidden", "failed", target_label="clip.mp4"), [], None, None),
]


def save(db: Session, values: dict[str, Any], parts: list[dict[str, Any]]) -> ActivityEvent:
    task = ActivityEvent(**{"changes": None, **values})
    db.add(task)
    db.flush()

    for part in parts:
        db.add(
            ActivityEvent(**{**event(values["action"], values["outcome"]), **part}, parent_event_id=task.id)
        )

    db.flush()

    return task


@pytest.mark.parametrize(
    ("values", "parts", "title", "detail"), [row[1:] for row in TABLE], ids=[r[0] for r in TABLE]
)
def test_a_line_says_what_the_event_tells_for_certain(
    db: Session, values: dict, parts: list, title: str | None, detail: str | None
):
    [line] = present(db, [save(db, values, parts)])

    assert (line.title, line.detail) == (title or SUMMARY, detail)


@pytest.mark.parametrize("outcome", get_args(Outcome))
def test_every_action_with_every_outcome_and_nothing_else_stays_true(db: Session, outcome: str):
    """No fact is there, and the target is gone. Success is only said of what succeeded."""
    for action, found in ACTIONS.items():
        bare = event(action, outcome)
        [line] = present(db, [save(db, bare, [])])
        said = " ".join(text for text in (line.title, line.detail, line.history_title) if text)

        assert "None" not in said, action
        assert "{" not in said, action

        if outcome not in found.outcomes:
            assert line.title == SUMMARY, action


def test_a_part_of_an_undo_that_put_nothing_back_does_not_say_so(db: Session):
    first = save(db, event("file.hidden", target_label="clip.mp4"), [])
    whole = save(db, event("file.hidden.undone", corrects_event_id=first.id), [])
    part = save(db, event("file.hidden.undone", corrects_event_id=first.id, parent_event_id=whole.id), [])

    [line] = present(db, [part])

    assert line.title == SUMMARY


def test_what_an_answer_took_back_is_named_and_marked(db: Session):
    """These three have an action of their own, and no key of an undo."""
    for action, taken_back in (
        ("match.accepted", "match.decision_undone"),
        ("file.owner_data_carried_over", "file.owner_data_carry_over_undone"),
        ("media.frame_removed", "media.frame_restored"),
    ):
        first = save(db, event(action, target_label="clip.mp4"), [])
        later = save(db, event(taken_back, corrects_event_id=first.id), [])
        [line, undo] = present(db, [first, later])

        assert line.undone_by is not None and line.undone_by.id == later.id
        assert undo.title == f"Undid “{SUMMARY}”"


# ---------------------------------------------------------------- the actions in the code

# The functions that get an action without its name in the call. An action that is put together while
# running is seen by `every_event_has_a_sentence` in conftest, in every test that makes the app write one.
WRITERS = (
    "_change_recording",
    "_record",
    "_record_refusal",
    "_recorded",
    "_save",
    "_save_alias_change",
    "record_change",
)
ACTION_FORM = re.compile(r"^[a-z_]+\.[a-z_]+$")


def _recorded_in_the_code() -> set[str]:
    """The texts given as `action` where an event is written, and those that a name for it stands for."""
    found: set[str] = set()

    for path in SOURCE.rglob("*.py"):
        if SOURCE / "activity" in path.parents:
            continue

        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.keyword) and node.arg == "action":
                found |= _texts(node.value)
            elif isinstance(node, ast.Call) and _name(node.func) in WRITERS:
                found |= {text for argument in node.args for text in _texts(argument)}
            elif isinstance(node, ast.Assign) and any(
                "action" in _name(item).lower() for item in node.targets
            ):
                found |= _texts(node.value)

    return {text for text in found if ACTION_FORM.match(text)}


def _texts(node: ast.AST) -> set[str]:
    return {
        item.value
        for item in ast.walk(node)
        if isinstance(item, ast.Constant) and isinstance(item.value, str)
    }


def _name(node: ast.AST) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def test_every_action_has_a_sentence():
    actions = _recorded_in_the_code()

    # Guards the search itself.
    assert {"bookmark.added", "game.corrected", "scan.finished", "auth.sign_in", "copy.accepted"} <= actions
    assert sorted(actions - set(ACTIONS) - set(RETIRED_ACTIONS)) == []
