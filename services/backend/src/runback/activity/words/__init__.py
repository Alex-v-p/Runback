"""The words and the kind of every action in the history.

`describe` gives the words of one event. An undo takes its words from what it undid, so no action needs
words of its own for that.
"""

from runback.activity.models import ActivityEvent, Outcome
from runback.activity.undo import NOT_BACK, UNDO_KEY_PREFIX
from runback.activity.words import access, demo, files, games, library, work  # noqa: F401  (registers the writers)
from runback.activity.words.base import ACTIONS, NO_PARTS, READS_PARTS, Kind, Line, Parts, Words

__all__ = [
    "ACTIONS",
    "NO_PARTS",
    "READS_PARTS",
    "RETIRED_ACTIONS",
    "RETIRED_PREFIXES",
    "Kind",
    "Parts",
    "Words",
    "actions_of",
    "describe",
    "has_words",
    "is_undo",
    "kind_of",
]

UNDONE_SUFFIX = ".undone"

# Actions of their own that take back the event they correct, without the name or key of an undo.
TAKES_BACK = ("match.decision_undone", "file.owner_data_carry_over_undone", "media.frame_restored")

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


def has_words(action: str, outcome: Outcome) -> bool:
    """Whether a sentence was made for this ending of this action. Without one the saved summary shows."""
    if action.endswith(UNDONE_SUFFIX):
        return base_action(action) in ACTIONS and outcome == "succeeded"

    found = ACTIONS.get(action)

    return found is not None and outcome in found.outcomes


def is_undo(event: ActivityEvent) -> bool:
    """Also a change of the library that undid one, which is saved under an ordinary action."""
    has_undo_key = (event.idempotency_key or "").startswith(UNDO_KEY_PREFIX)
    takes_back = event.action in TAKES_BACK and event.corrects_event_id is not None

    return event.action.endswith(UNDONE_SUFFIX) or has_undo_key or takes_back


def describe(
    event: ActivityEvent, parts: Parts = NO_PARTS, first_change: Words | None = None, depth: int = 0
) -> Words:
    """For an undo, give the words of the first change of its chain and how many undos lie in between.

    Falls back to the saved summary, which was true when it was written, for an action or outcome without
    words and for an event that is too old to hold what the words need.
    """
    saved = Words(event.summary, history=event.summary)

    if first_change is not None and depth > 0 and event.outcome == "succeeded":
        return _undo_words(event, parts, first_change, depth) or saved

    if not has_words(event.action, event.outcome) or event.action.endswith(UNDONE_SUFFIX):
        return saved

    return ACTIONS[event.action].write(Line(event, parts)) or saved


def _undo_words(event: ActivityEvent, parts: Parts, first: Words, depth: int) -> Words | None:
    put_nothing_back = (
        event.action.endswith(UNDONE_SUFFIX)
        and not parts.count
        and all(name == NOT_BACK for name in event.changes or {})
    )

    # A part of an undo that stayed as it is now: its summary says so.
    if put_nothing_back and event.parent_event_id is not None:
        return None

    # An undo of an undo puts the first change back and names it, so there are never quotes in quotes.
    verb = "Undid" if depth % 2 else "Put back"
    detail = "Everything stayed as it is now." if put_nothing_back else _what_stayed(event)

    return Words(f"{verb} “{first.title}”", detail, f"{verb} “{first.history or first.title}”")


def _what_stayed(event: ActivityEvent) -> str | None:
    """What an undo left where the owner has it now, which only the undo itself knows."""
    return files.stayed_after_undo(Line(event))
