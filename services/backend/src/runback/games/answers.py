"""Whether the owner accepted what Runback had found, or chose something else.

The server compares, whatever button was pressed. It must be done when the answer is given: later the
suggestion may be another one.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from runback.core.db import Json
from runback.core.enums import Answer, Origin
from runback.core.names import name_key
from runback.games.models import DatePrecision, Game

# What the page offers as a choice. The time inside the video is shown, but never offered as the date.
OFFERED_DATES = ("file_name", "year_folder")


def answer_about_game(
    game: Game | None, *, current_game_id: Any, current_origin: Origin | None, evidence: Json | None
) -> Answer:
    """`evidence` holds the candidates, when there was no sure suggestion.

    A game chosen while another rule of the owner counted is always a choice, also when it equals the
    suggestion.
    """
    if game is None or current_origin == "owner":
        return "chosen"

    if current_game_id is not None:
        return "confirmed" if current_game_id == game.id else "chosen"

    candidates: list[Mapping[str, Any]] = (evidence or {}).get("candidates", [])
    is_candidate = any(
        candidate["game_id"] == str(game.id)
        # A title that had no game yet, for which this decision made one.
        or (candidate["game_id"] is None and name_key(candidate["title"]) == game.title_key)
        for candidate in candidates
    )

    return "confirmed" if is_candidate else "chosen"


def answer_about_date(
    value: datetime | None, precision: DatePrecision | None, evidence: Json | None
) -> Answer:
    """The same day without the time counts as equal.

    ASSUMPTION(marks-06): so does the same minute without the seconds, but a year only equals a year.
    """
    if value is None or precision is None:
        return "chosen"

    clues: list[Mapping[str, Any]] = (evidence or {}).get("clues", [])

    return (
        "confirmed"
        if any(clue["source"] in OFFERED_DATES and _is_same_date(value, precision, clue) for clue in clues)
        else "chosen"
    )


def _is_same_date(value: datetime, precision: DatePrecision, clue: Mapping[str, Any]) -> bool:
    found = datetime.fromisoformat(clue["value"])

    if precision == clue["precision"]:
        return value == found

    if precision == "day" and clue["precision"] in ("minute", "second"):
        return value.date() == found.date()

    return precision == "minute" and clue["precision"] == "second" and value == found.replace(second=0)
