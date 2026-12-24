"""Games, playthroughs, dates, copies and links."""

from datetime import datetime
from typing import Any

from runback.activity.words.base import Line, Words, after_game, counted, listed, words_for

NO_GAME = "No game yet"


def _games_before(line: Line) -> list[str]:
    """The games the recordings had, from the event and its parts."""
    found: list[str] = []

    for part in [line, *(Line(part) for part in line.parts)]:
        found += [game["name"] for game in part.context.get("earlier_games", []) if game.get("name")]

    return list(dict.fromkeys(found))


def _reach(line: Line) -> str | None:
    scope = line.facts.get("scope")

    if scope == "folder":
        return "This folder and everything in it."

    if scope == "name" and line.event.target_label:
        return f"Names that start with “{line.event.target_label}”."

    return None


@words_for("game.corrected", kind="games")
def game_corrected(line: Line) -> Words | None:
    items = line.items()
    first = items[0]
    game = first.name_of("game")
    # One rule for a folder or a name changes many recordings.
    number = len(items) if len(items) > 1 else first.facts.get("changed", 1)
    subject = counted(number, "recording") if number > 1 else first.subject
    before = _games_before(line)

    # An older event says nothing about the game of then, and its summary does.
    if subject is None or (game is None and first.facts.get("no_game") is None and not first.context):
        return None

    now = game or ("Not a game" if first.facts.get("no_game") == "not_a_game" else NO_GAME)
    previous = f"from {before[0]} " if len(before) == 1 else ""

    if game is None and first.facts.get("no_game") == "not_a_game":
        title = f"Marked {subject} as Not a game"
        detail = f"{listed(before)} before." if before else None

        return Words(title, detail, "Marked as Not a game")

    return Words(
        f"Changed {subject} {previous}to {now}",
        _reach(first),
        f"Changed the game {previous}to {now}",
    )


@words_for("game.correction_removed", kind="games")
def rule_removed(line: Line) -> Words | None:
    label = line.event.target_label

    if label is None:
        return None

    return Words("Removed a game rule", f"For “{label}”.", "Removed")


@words_for("game.suggestion_rejected", kind="games")
def suggestion_rejected(line: Line) -> Words | None:
    refused = line.facts.get("refused_game", {}).get("name")
    subject = line.subject

    if refused is None or subject is None:
        return None

    return Words(f"Said {subject} isn’t {refused}", f"It stays in {NO_GAME}.", f"Said it isn’t {refused}")


@words_for("game.renamed", kind="games")
def game_renamed(line: Line) -> Words | None:
    renamed = line.change("title")

    if renamed is None:
        return None

    before, after = renamed

    return Words(f"Renamed {before} to {after}", "Folders keep their names.", f"Renamed from {before}")


@words_for("game.merged", kind="games")
def games_joined(line: Line) -> Words | None:
    merged = line.change("merged_into_id")
    joined = line.event.target_label

    if merged is None or joined is None or (into := line.named("game", merged[1])) is None:
        return None

    return Words(f"Joined {joined} with {into}", None, f"Joined with {joined}")


def _alias(line: Line, title: str, history: str, detail: str | None = None) -> Words | None:
    alias = line.facts.get("alias")
    game = line.event.target_label

    if alias is None or game is None:
        return None

    return Words(title.format(alias=alias, game=game), detail, history.format(alias=alias))


@words_for("game.alias_added", kind="games")
def alias_added(line: Line) -> Words | None:
    return _alias(line, "Added “{alias}” as another name of {game}", "Added “{alias}” as another name")


@words_for("game.alias_accepted", kind="games")
def alias_accepted(line: Line) -> Words | None:
    return _alias(line, "Said {alias} and {game} are the same game", "Said {alias} is the same game")


@words_for("game.alias_rejected", kind="games")
def alias_rejected(line: Line) -> Words | None:
    return _alias(
        line,
        "Said {game} and {alias} are different games",
        "Said {alias} is a different game",
        "Runback had suggested to join them.",
    )


@words_for("recordings.reviewed", kind="games")
def recordings_reviewed(line: Line) -> Words:
    items = line.items()
    games = list(dict.fromkeys(name for item in items if (name := item.name_of("game"))))
    subject = counted(len(items), "recording") if len(items) > 1 else line.subject or "a recording"
    title = f"Answered for {subject}"

    return Words(title, f"{listed(games)}." if games else None, "Answered while it was new")


def _check_up(line: Line, title: str, history: str) -> Words:
    if line.count > 1:
        return Words(title.format(f"{line.count} questions"), None, history)

    return Words(title.format("a question"), line.event.target_label, history)


@words_for("check_up.dismissed", kind="games")
def put_under_later(line: Line) -> Words:
    return _check_up(line, "Put {} under Later", "Put its question under Later")


@words_for("check_up.brought_back", kind="games")
def brought_back(line: Line) -> Words:
    return _check_up(line, "Brought {} back to Check-up", "Brought its question back")


# ---------------------------------------------------------------- playthroughs


def _playthrough_of(line: Line, side: int) -> str | None:
    """Side 0 is where a recording was, side 1 where it is now."""
    place = line.change("own_place")

    if place is None or place[side] is None:
        return None

    return line.named("playthrough", place[side].get("playthrough_id"))


@words_for("playthroughs.organised", kind="playthroughs")
def organised(line: Line) -> Words:
    game = line.event.target_label
    owner = f"{game}’s playthroughs" if game else "playthroughs"

    if line.count == 1:
        return Words(f"Changed {owner}", None, "Changed the playthroughs")

    return Words(f"{line.count} changes to {owner}", "Saved together.", f"{line.count} changes")


@words_for("playthrough.recordings_added", kind="playthroughs")
def recordings_added(line: Line) -> Words | None:
    added = [Line(part) for part in line.parts if part.target_type == "recording"] or [line]
    name = next((found for part in added if (found := _playthrough_of(part, 1))), None)

    if name is None:
        return None

    number = len(added)
    subject = added[0].subject if number == 1 else counted(number, "recording")
    before = list(dict.fromkeys(found for part in added if (found := _playthrough_of(part, 0))))
    detail = f"Before: {listed(before)}." if before else "They had no playthrough before."

    if number == 1:
        detail = f"Before: {before[0]}." if before else "It had no playthrough before."

    return Words(
        f"Grouped {subject} under {name}",
        after_game(line, detail),
        f"Grouped {counted(number, 'recording')} here",
    )


# ---------------------------------------------------------------- dates and names of a recording


def _date_text(value: Any) -> str | None:
    """“14 March 2024”, with no more than how precise it is."""
    if not isinstance(value, dict) or value.get("local") is None:
        return None

    moment = datetime.fromisoformat(value["local"])

    match value.get("precision"):
        case "year":
            return str(moment.year)
        case "month":
            return f"{moment:%B %Y}"
        case _:
            return f"{moment.day} {moment:%B %Y}"


@words_for("recording.date_set", kind="dates-links")
def date_set(line: Line) -> Words | None:
    subject = line.subject
    date = line.change("own_date")

    if subject is None or date is None:
        return None

    text = _date_text(date[1])
    answer = line.change("date_answer")

    if text is None:
        return Words(
            f"Set the date of {subject} to unknown", after_game(line, None), "Set the date to unknown"
        )

    if answer and answer[1] == "confirmed":
        return Words(f"Confirmed the date of {subject}", after_game(line, f"{text}."), "Confirmed the date")

    return Words(f"Set the date of {subject} to {text}", after_game(line, None), f"Set the date to {text}")


@words_for("recording.date_cleared", kind="dates-links")
def date_cleared(line: Line) -> Words | None:
    subject = line.subject

    if subject is None:
        return None

    date = line.change("own_date")
    earlier = _date_text(date[0]) if date else None

    return Words(
        f"Put the date of {subject} back to automatic",
        after_game(line, f"Your date was {earlier}." if earlier else None),
        "Put the date back to automatic",
    )


@words_for("recording.renamed", kind="dates-links")
def recording_renamed(line: Line) -> Words | None:
    renamed = line.change("title")
    file = line.name_of("file")

    if renamed is None or file is None:
        return None

    if renamed[1] is None:
        return Words(
            f"Took the name off {file}", after_game(line, f"It was “{renamed[0]}”."), "Took the name off"
        )

    return Words(f"Named {file} “{renamed[1]}”", after_game(line, None), f"Named it “{renamed[1]}”")


# ---------------------------------------------------------------- copies and sessions


def _pair(line: Line) -> tuple[str, str] | None:
    """The original and the copy of a decision about one pair."""
    original = line.facts.get("original", {}).get("name")
    copy = line.facts.get("copy", {}).get("name")

    return (original, copy) if original and copy else None


def _pairs(line: Line, one: str, many: str, history: str) -> Words | None:
    items = line.items()

    if len(items) > 1:
        return Words(many.format(f"{len(items)} pairs"), None, history)

    found = _pair(items[0])

    if found is None:
        return None

    original, copy = found

    return Words(one.format(original=original, copy=copy), after_game(line, None), history)


@words_for("copy.accepted", kind="dates-links")
def copies_confirmed(line: Line) -> Words | None:
    first = line.items()[0]

    if len(line.items()) == 1 and first.facts.get("relation") not in (None, "same_timeline"):
        return _pairs(first, "Made {copy} a part of {original}", "", "Made a part of another")

    return _pairs(
        line,
        "Confirmed that {original} and {copy} are the same recording",
        "Confirmed that {} are the same recording",
        "Confirmed the same recording",
    )


@words_for("copy.rejected", kind="dates-links")
def copies_refused(line: Line) -> Words | None:
    return _pairs(
        line,
        "Said {copy} is not the same recording as {original}",
        "Said that {} are not the same recording",
        "Said it is not the same recording",
    )


@words_for("copy.separated", kind="dates-links")
def copy_separated(line: Line) -> Words | None:
    subject = line.event.target_label

    if subject is None:
        return None

    return Words(
        f"Made {subject} a recording of its own again",
        after_game(line, None),
        "Made a recording of its own again",
    )


@words_for("copy.alignment_confirmed", kind="dates-links")
def alignment_confirmed(line: Line) -> Words | None:
    subject = line.event.target_label

    if subject is None:
        return None

    offset = line.change("offset_ms")
    detail = None

    if offset and offset[1] is not None:
        detail = f"{offset[1] / 1000:g} seconds apart." if offset[1] else "They start together."

    return Words(
        f"Said how the versions of {subject} run together",
        after_game(line, detail),
        "Said how its versions run together",
    )


# ---------------------------------------------------------------- linked files


def _link(line: Line, title: str, history: str) -> Words | None:
    file = line.event.target_label
    target = line.facts.get("linked_to", {})
    name = target.get("name")

    if file is None or name is None:
        return None

    name = f"all of {name}" if target.get("type") == "playthrough" else name

    return Words(
        title.format(file=file, name=name), after_game(line, None), history.format(file=file, name=name)
    )


@words_for("companion.linked", "companion.accepted", kind="dates-links")
def file_linked(line: Line) -> Words | None:
    return _link(line, "Linked {file} to {name}", "Linked to {name}")


@words_for("companion.removed", kind="dates-links")
def link_removed(line: Line) -> Words | None:
    return _link(line, "Removed the link between {file} and {name}", "Removed the link to {name}")


@words_for("companion.rejected", kind="dates-links")
def link_refused(line: Line) -> Words | None:
    return _link(line, "Said {file} doesn’t belong to {name}", "Said it doesn’t belong to {name}")
