"""What a history line is made from, and the registry of the actions that have words.

Words are made while an entry is shown, from the action, its `changes`, the names of then (`context`,
`facts`) and its parts. History cannot be changed, so nothing is written back.

A sentence is a promise that it happened. A writer only says what the event tells for certain: it says less
when a fact is missing, and returns None when nothing is left to say. The line then shows the summary that was
saved with the event, which was true when it was written. The same goes for an outcome that the writer was not
made for.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from runback.activity.models import ActivityEvent, Outcome
from runback.core.db import Json

# The kinds of the filter, under the names of the address (rule 89). The second kinds `new-files` and
# `check-up` come on top of these; they are stored as marks.
Kind = Literal[
    "games",
    "playthroughs",
    "dates-links",
    "bookmarks-notes",
    "searches",
    "new-files",
    "check-up",
    "found-files",
    "hidden",
    "sources",
    "preparing",
    "access",
]

NAMES_UNDER_A_SENTENCE = 2


@dataclass(frozen=True)
class Words:
    # The sentence of Activity. It starts with what was done; who did it stands beside it.
    title: str
    # The second line.
    detail: str | None = None
    # The sentence in the history of the thing itself, where its name is not repeated.
    history: str | None = None


@dataclass(frozen=True)
class Parts:
    """What a sentence can need of the parts of an event, which can be thousands."""

    count: int = 0
    has_failed: bool = False
    # The parts themselves, only for the actions in `READS_PARTS`.
    read: Sequence[ActivityEvent] = ()
    # Only for a check: how many of its files each game has, and under None those without one.
    games: Mapping[str | None, int] = field(default_factory=dict)


NO_PARTS = Parts()

# Actions whose sentence reads the parts one by one. The decisions behind them have a limit of their own.
READS_PARTS = (
    "game.corrected",
    "recordings.reviewed",
    "playthroughs.organised",
    "playthrough.recordings_added",
    "copy.accepted",
    "copy.rejected",
    "bookmarks.added",
    "bookmarks.removed",
)


@dataclass(frozen=True)
class Line:
    """One event with its parts, and the reading of its stored names."""

    event: ActivityEvent
    parts: Parts = NO_PARTS

    @property
    def changes(self) -> Json:
        return self.event.changes or {}

    @property
    def facts(self) -> Json:
        return self.event.facts or {}

    @property
    def context(self) -> Json:
        return self.event.context or {}

    @property
    def count(self) -> int:
        """How many things it is about."""
        return self.parts.count or 1

    def decided(self, rule: Callable[["Line"], bool]) -> list["Line"]:
        """What was decided about. A decision also saves parts for what only followed from it, such as a
        recording that left its playthrough; `rule` tells them apart. Without parts it is the event itself.
        """
        if not self.parts.count:
            return [self]

        return [line for line in (Line(part) for part in self.parts.read) if rule(line)]

    def name_of(self, subject: str) -> str | None:
        """The name of then: `file`, `recording`, `game`, `playthrough`, `folder`, `year` or `source`."""
        found = self.context.get(subject)

        name = found.get("name") if isinstance(found, dict) else None

        return None if name is None else str(name)

    def named(self, kind: str, item_id: Any) -> str | None:
        """A game, playthrough or recording that the changes refer to by id."""
        name = self.facts.get("names", {}).get(f"{kind}:{item_id}")

        return None if name is None else str(name)

    @property
    def subject(self) -> str | None:
        """The one file or recording it is about."""
        return self.name_of("file") or self.event.target_label or self.name_of("recording")

    def change(self, name: str) -> tuple[Any, Any] | None:
        """The before and after of a field of the event's own target, or else of the only row that has it."""
        found = self.changes.get(name)

        if found is None:
            rows = [value for key, value in self.changes.items() if key.endswith(f".{name}")]
            found = rows[0] if len(rows) == 1 else None

        return (found["before"], found["after"]) if isinstance(found, dict) else None

    def part_names(self, subject: str) -> list[str]:
        """The different names of then among the parts, in their order. Nothing when one has no name."""
        return names_of_all([Line(part) for part in self.parts.read], subject)


def names_of_all(lines: Sequence[Line], subject: str) -> list[str]:
    """The different names, or nothing when one line has none: "From Terraria" is about all of them."""
    names = [line.name_of(subject) for line in lines]

    return [] if None in names else list(dict.fromkeys(name for name in names if name))


type Writer = Callable[[Line], Words | None]


@dataclass(frozen=True)
class Action:
    kind: Kind
    write: Writer
    # The outcomes that the writer has true words for.
    outcomes: tuple[Outcome, ...]


ACTIONS: dict[str, Action] = {}

DONE: tuple[Outcome, ...] = ("succeeded",)
# The owner's no. It was saved as succeeded before there was an outcome for it.
SAID_NO: tuple[Outcome, ...] = ("rejected", "succeeded")


def words_for(*actions: str, kind: Kind, outcomes: tuple[Outcome, ...] = DONE) -> Callable[[Writer], Writer]:
    def register(writer: Writer) -> Writer:
        for action in actions:
            if action in ACTIONS:
                raise ValueError(f"{action} has words already")

            ACTIONS[action] = Action(kind, writer, outcomes)

        return writer

    return register


def clock_text(position_ms: int) -> str:
    """1:02:03, or 2:03 below an hour."""
    minutes, seconds = divmod(position_ms // 1000, 60)
    hours, minutes = divmod(minutes, 60)

    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def counted(number: int, one: str, many: str | None = None) -> str:
    return f"1 {one}" if number == 1 else f"{number} {many or one + 's'}"


def listed(names: Sequence[str]) -> str:
    """“a, b and 3 others”, with every name when there are few."""
    if len(names) > NAMES_UNDER_A_SENTENCE + 1:
        rest = len(names) - NAMES_UNDER_A_SENTENCE

        return f"{', '.join(names[:NAMES_UNDER_A_SENTENCE])} and {rest} others"

    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def after_game(line: Line, rest: str | None) -> str | None:
    """The second line starts with the game, when there is one."""
    game = line.name_of("game")

    if game is None:
        return rest

    return f"{game}. {rest}" if rest else f"{game}."
