"""The words and the kind of every action in the history.

`describe` gives the words of one event. An undo takes its words from what it undid, so no action needs
words of its own for that.
"""

from collections.abc import Sequence

from runback.activity.models import ActivityEvent
from runback.activity.undo import UNDO_KEY_PREFIX
from runback.activity.words import access, files, games, library, work  # noqa: F401  (registers the writers)
from runback.activity.words.base import ACTIONS, Kind, Line, Words

__all__ = [
    "ACTIONS",
    "RETIRED_ACTIONS",
    "RETIRED_PREFIXES",
    "Kind",
    "Words",
    "actions_of",
    "describe",
    "is_undo",
    "kind_of",
]

UNDONE_SUFFIX = ".undone"

# Actions that are not written any more, and whose old lines stay out of the list (activity-19).
RETIRED_ACTIONS = (
    "scan.requested",
    "match.comparison_requested",
    "library.recognised",
    "playthrough.recordings_left",
)
RETIRED_PREFIXES = ("job.",)


def base_action(action: str) -> str:
    """The action that an undo, or an undo of an undo, goes back to."""
    while action.endswith(UNDONE_SUFFIX):
        action = action.removesuffix(UNDONE_SUFFIX)

    return action


def kind_of(action: str) -> Kind | None:
    found = ACTIONS.get(base_action(action))

    return None if found is None else found.kind


def actions_of(kind: Kind) -> list[str]:
    return [action for action, found in ACTIONS.items() if found.kind == kind]


def is_undo(event: ActivityEvent) -> bool:
    """Also a change of the library that undid one, which is saved under an ordinary action."""
    has_undo_key = (event.idempotency_key or "").startswith(UNDO_KEY_PREFIX)

    return event.action.endswith(UNDONE_SUFFIX) or has_undo_key


def describe(
    event: ActivityEvent,
    parts: Sequence[ActivityEvent] = (),
    first_change: Words | None = None,
    depth: int = 0,
) -> Words:
    """For an undo, give the words of the first change of its chain and how many undos lie in between.

    Falls back to the saved summary, which was true when it was written, for an action without words and
    for an event that is too old to hold what the words need.
    """
    if first_change is not None and depth > 0:
        return _undo_words(event, first_change, depth)

    action = ACTIONS.get(event.action)
    words = None if action is None else action.write(Line(event, parts))

    return words or Words(event.summary, history=event.summary)


def _undo_words(event: ActivityEvent, first: Words, depth: int) -> Words:
    # An undo of an undo puts the first change back and names it, so there are never quotes in quotes.
    verb = "Undid" if depth % 2 else "Put back"

    return Words(f"{verb} “{first.title}”", None, f"{verb} “{first.history or first.title}”")
