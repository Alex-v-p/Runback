"""Which games the names of a file and its folders point to, as candidates for the owner."""

from collections.abc import Mapping
from typing import TypedDict

from runback.games.models import (
    Game,
)
from runback.games.recognition import CONFIDENCE, ClueKind, TitleClue
from runback.games.titlebook import TitleBook
from runback.games.titles import (
    relation_by_abbreviation,
    titles_in_file_name,
)


class GameCandidate(TypedDict):
    """A game the file may belong to. `game_id` is None when the title has no game yet."""

    game_id: str | None
    title: str
    kind: ClueKind
    reason: str
    confidence: float


def candidate_for(game: Game | None, title: str, kind: ClueKind, reason: str) -> GameCandidate:
    return GameCandidate(
        game_id=None if game is None else str(game.id),
        title=title if game is None else game.title,
        kind=kind,
        reason=reason,
        confidence=CONFIDENCE[kind],
    )


def folder_candidates(clue: TitleClue, titles: TitleBook) -> list[GameCandidate]:
    """The games that the title of a folder may stand for, when it is no sure clue."""
    candidates: list[GameCandidate] = []

    for title in (clue.title, clue.other_title):
        if title is None:
            continue

        game = titles.find(title)
        candidates.append(candidate_for(game, title, clue.kind, clue.reason))

        if game is not None:
            continue

        for other in titles.live_games():
            kind = relation_by_abbreviation(title, other.title)

            if kind is not None:
                reason = f"The folder name “{title}” may be short for “{other.title}”."
                candidates.append(
                    candidate_for(other, other.title, "initials" if kind == "initials" else "numeral", reason)
                )

    return candidates


def file_name_candidates(stem: str, games_by_title_key: Mapping[str, Game]) -> list[GameCandidate]:
    """The games whose whole title stands in the name of a file."""
    found = titles_in_file_name(stem, games_by_title_key)
    games = [games_by_title_key[key] for key in sorted(found)]

    return [
        candidate_for(game, game.title, "file_name", f"The file name contains “{game.title}”.")
        for game in games
    ]
