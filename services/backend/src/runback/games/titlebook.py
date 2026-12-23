"""Finding the game for a written title, and making games for titles that are new."""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from runback.core.names import name_key
from runback.games.models import Game, GameAlias
from runback.games.titles import count_spellings, preferred_spelling, relation_by_abbreviation

SAME_NAME = "same_name"


class TitleBook:
    """All games with their titles and aliases, read once.

    An exact spelling goes before a comparable one, so that two games the owner separated can share a
    name key ("Beat Saber" and "BeatSaber").
    """

    def __init__(self, db: Session) -> None:
        self._db = db
        self._games = {game.id: game for game in db.scalars(select(Game).order_by(Game.created_at, Game.id))}
        self._aliases = list(db.scalars(select(GameAlias).order_by(GameAlias.id)))
        self._found: dict[str, Game | None] = {}
        self._index()

    def _index(self) -> None:
        self._found.clear()
        self._by_title: dict[str, Game] = {}
        self._by_alias: dict[str, Game] = {}
        self._by_key: dict[str, list[Game]] = {}
        self._refused = {(alias.alias, alias.game_id) for alias in self._aliases if alias.state == "rejected"}

        # Games in use first: the title of a merged game may be in use again for another one.
        for game in sorted(self._games.values(), key=lambda game: game.merged_into_id is not None):
            target = self.final(game.id)

            if target is None:
                continue

            self._by_title.setdefault(game.title, target)
            self._by_key.setdefault(game.title_key, []).append(target)

        for alias in self._aliases:
            target = self.final(alias.game_id)

            if alias.state == "accepted" and target is not None:
                self._by_alias.setdefault(alias.alias, target)
                self._by_key.setdefault(alias.alias_key, []).append(target)

    def final(self, game_id: UUID | None) -> Game | None:
        """The game itself, or the one it was merged into. None when it was removed."""
        game = self._games.get(game_id) if game_id else None

        while game is not None and game.merged_into_id is not None:
            game = self._games.get(game.merged_into_id)

        return None if game is None or game.removed_at is not None else game

    def final_id(self, game_id: UUID | None) -> UUID | None:
        game = self.final(game_id)

        return None if game is None else game.id

    def live_games(self) -> list[Game]:
        return [
            game for game in self._games.values() if game.merged_into_id is None and game.removed_at is None
        ]

    def find(self, title: str) -> Game | None:
        if title not in self._found:
            self._found[title] = self._find(title)

        return self._found[title]

    def _find(self, title: str) -> Game | None:
        exact = self._by_title.get(title) or self._by_alias.get(title)

        if exact is not None:
            return exact

        candidates = self._by_key.get(name_key(title), [])

        return next((game for game in candidates if (title, game.id) not in self._refused), None)

    def add_titles(self, titles: Iterable[str]) -> list[Game]:
        """Makes sure that every title has a game. Returns the new games."""
        created: list[Game] = []

        # Sorted, so the result does not depend on the order in which folders were found.
        for _, spellings in sorted(count_spellings(titles).items()):
            unknown = {title: count for title, count in spellings.items() if self.find(title) is None}

            if unknown:
                title = preferred_spelling(unknown)
                game = Game(title=title, title_key=name_key(title), origin="suggested")
                self._db.add(game)
                self._db.flush()
                self._games[game.id] = game
                self._index()
                created.append(game)

            for title in sorted(spellings):
                self._remember_spelling(title)

        if created:
            self._suggest_abbreviations(created)

        return created

    def _remember_spelling(self, title: str) -> None:
        """Another spelling is grouped at once and stays visible as a suggestion that can be refused."""
        game = self.find(title)

        if game is None or title == game.title:
            return

        known = any(alias.alias == title and self.final(alias.game_id) is game for alias in self._aliases)

        if known or title in self._by_title or title in self._by_alias:
            return

        reason = f"“{title}” and “{game.title}” differ only in case, spaces or punctuation."
        self._add_suggested_alias(game, title, {"kind": SAME_NAME, "reason": reason})

    def _suggest_abbreviations(self, created: list[Game]) -> None:
        """Two games of which one title may be short for the other. Suggested only, never applied."""
        for new in created:
            for other in self.live_games():
                for short, full in ((new, other), (other, new)):
                    kind = relation_by_abbreviation(short.title, full.title)

                    if kind is None or self._has_alias(full, short.title):
                        continue

                    # The same words with another numeral hold both ways; one suggestion is enough.
                    if kind == "numeral" and self._has_alias(short, full.title):
                        continue

                    reason = f"“{short.title}” may be short for “{full.title}”."
                    self._add_suggested_alias(full, short.title, {"kind": kind, "reason": reason})

    def _has_alias(self, game: Game, title: str) -> bool:
        return any(alias.alias == title and alias.game_id == game.id for alias in self._aliases)

    def _add_suggested_alias(self, game: Game, title: str, evidence: dict[str, str]) -> None:
        alias = GameAlias(
            game_id=game.id,
            alias=title,
            alias_key=name_key(title),
            origin="suggested",
            state="suggested",
            evidence=evidence,
        )
        self._db.add(alias)
        self._aliases.append(alias)
