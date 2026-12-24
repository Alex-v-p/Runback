"""What a history line is made from, and the registry of the actions that have words.

Words are made while an entry is shown, from the action, its `changes`, the names of then (`context`,
`facts`) and its parts. History cannot be changed, so nothing is written back. An event from before a fact
was recorded makes a writer return None, and the line then shows the summary that was saved with it.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from runback.activity.models import ActivityEvent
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
class Line:
    """One event with its parts, and the reading of its stored names."""

    event: ActivityEvent
    parts: Sequence[ActivityEvent] = ()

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
        return len(self.parts) or 1

    def items(self) -> list["Line"]:
        """What was decided about: the parts without the playthroughs that only followed, or itself."""
        parts = [Line(part) for part in self.parts if part.target_type != "playthrough"]

        return parts or [self]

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
        """The different names of then among the parts, in their order."""
        names = (Line(part).name_of(subject) for part in self.parts)

        return list(dict.fromkeys(name for name in names if name))


type Writer = Callable[[Line], Words | None]


@dataclass(frozen=True)
class Action:
    kind: Kind
    write: Writer


ACTIONS: dict[str, Action] = {}


def words_for(*actions: str, kind: Kind) -> Callable[[Writer], Writer]:
    def register(writer: Writer) -> Writer:
        for action in actions:
            if action in ACTIONS:
                raise ValueError(f"{action} has words already")

            ACTIONS[action] = Action(kind, writer)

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
