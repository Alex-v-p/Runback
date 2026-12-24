"""Every action of the app has a sentence and a kind, and an old event still says something true."""

import ast
import re
from pathlib import Path
from uuid import uuid4

from runback.activity.models import ActivityEvent
from runback.activity.words import ACTIONS, RETIRED_ACTIONS, describe

SOURCE = Path(__file__).resolve().parents[2] / "src" / "runback"

# The first word of an action. A new one must be added here together with its sentences.
SUBJECTS = (
    "auth|bookmarks?|check_up|companion|copy|file|game|match|media|note|playthroughs?|recordings?"
    "|saved_search|scan|source|dataset|work"
)
# Not `bookmark.id`: foreign keys name a column of a table in the same form.
ACTION_TEXT = re.compile(rf"^(?:{SUBJECTS})\.(?![a-z_]*id$)[a-z_]+$")
# Put together while running, so they don't stand in the code as a whole.
BUILT_WHILE_RUNNING = {
    "source.available",
    "source.unavailable",
    "dataset.available",
    "dataset.unavailable",
    "match.accepted",
    "match.rejected",
}
# Texts of this form that are no action.
NOT_ACTIONS = {"scan.scanning"}


def _actions_in_the_code() -> set[str]:
    found = set(BUILT_WHILE_RUNNING)

    for path in SOURCE.rglob("*.py"):
        if SOURCE / "activity" / "words" in path.parents:
            continue

        tree = ast.parse(path.read_text())
        # Job kinds and names of settings have the same form.
        other_names = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id.endswith(("_KIND", "_JOB", "_KEY"))
                for target in node.targets
            )
        }
        skipped = {item for value in other_names for item in ast.walk(value)}

        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or node in skipped:
                continue

            if isinstance(node.value, str) and ACTION_TEXT.match(node.value):
                found.add(node.value)

    return found - NOT_ACTIONS - set(RETIRED_ACTIONS)


def test_every_action_has_a_sentence():
    actions = _actions_in_the_code()

    # Guards the search itself.
    assert {"bookmark.added", "game.corrected", "scan.finished", "auth.sign_in"} <= actions
    assert sorted(actions - set(ACTIONS)) == []


def test_an_event_without_the_new_fields_keeps_its_saved_summary_or_says_no_more_than_it_knows():
    for action in ACTIONS:
        event = ActivityEvent(
            id=uuid4(),
            action=action,
            target_type="entry",
            outcome="succeeded",
            summary="What was saved then",
        )

        words = describe(event)

        assert words.title
        said = " ".join(text for text in (words.title, words.detail, words.history) if text)
        assert "None" not in said, action
