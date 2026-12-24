"""Games, playthroughs, dates, copies and links."""

from datetime import datetime
from typing import Any

from runback.activity.words.base import (
    SAID_NO,
    Line,
    Words,
    after_game,
    counted,
    listed,
    names_of_all,
    words_for,
)

NO_GAME = "No game yet"


def _is_game_choice(line: Line) -> bool:
    """Not a recording that left its playthrough, or a playthrough that followed its folder."""
    has_rule = any(name.startswith("game_rule:") for name in line.changes)

    return "scope" in line.facts or has_rule or line.event.target_type == "game_rule"


def _chosen_game(line: Line, first: Line) -> str | None:
    if line.event.target_type == "game":
        return line.event.target_label

    return first.name_of("game")


def _game_before(choices: list[Line]) -> str | None:
    """The one game that everything that changed had. None when there were several, or none for some."""
    rows = {(game["id"], game["name"]) for item in choices for game in item.facts.get("earlier_games", [])}

    return next(iter(rows))[1] if len(rows) == 1 else None


def _unit(scope: str | None, target_type: str) -> str:
    """What was chosen. An older event has no scope, and an entry is then a file or a folder."""
    if scope == "entry":
        return "file"

    return "recording" if target_type == "recording" else "item"


def _reach(scope: str | None, subject: str | None) -> str | None:
    if scope == "folder":
        return "This folder and everything in it."

    if scope == "pattern" and subject:
        return f"Names that fit “{subject}”."

    return None


@words_for("game.corrected", kind="games")
def game_corrected(line: Line) -> Words | None:
    choices = line.decided(_is_game_choice)

    if not choices:
        return None

    first = choices[0]
    game = _chosen_game(line, first)
    is_no_game = first.facts.get("no_game") == "not_a_game"

    # An older event says nothing about the game of then, and its summary does.
    if game is None and not is_no_game:
        return None

    scope = first.facts.get("scope")
    label = first.event.target_label or first.subject
    counts = [item.facts.get("changed") for item in choices]
    # How many have another game now. None when an older event didn't count them.
    changed = None if None in counts else sum(count for count in counts if count is not None)

    if scope in ("folder", "pattern"):
        subject = counted(changed, "file") if changed else None
        reach = _reach(scope, label) if len(choices) == 1 else None
    elif len(choices) == 1:
        subject, reach = first.subject, None
    else:
        subject, reach = counted(len(choices), _unit(scope, first.event.target_type)), None

    if subject is None:
        for_now = f"{game or 'Not a game'}, for files you add later."

        return Words("Made a game rule", " ".join(text for text in (for_now, reach) if text), "Rule made")

    before = _game_before(choices)
    all_changed = changed is not None and (scope in ("folder", "pattern") or changed == len(choices))

    if is_no_game:
        was = f"{before} before." if before and all_changed else None

        return Words(f"Marked {subject} as Not a game", was or reach, "Marked as Not a game")

    if all(item.facts.get("answer") == "confirmed" for item in choices):
        return Words(f"Confirmed the game of {subject}", f"{game}.", "Confirmed the game")

    if not all_changed:
        return Words(f"Set the game of {subject} to {game}", reach, f"Set the game to {game}")

    previous = f"from {before} " if before else ""

    return Words(f"Changed {subject} {previous}to {game}", reach, f"Changed the game {previous}to {game}")


@words_for("game.correction_removed", kind="games")
def rule_removed(line: Line) -> Words | None:
    label = line.event.target_label

    if label is None:
        return None

    # A choice for one file or recording is no rule in the words of the page.
    if line.name_of("file") or line.name_of("recording"):
        return Words(f"Took back your choice of game for {label}", None, "Your choice of game was taken back")

    return Words("Removed a game rule", f"For “{label}”.", "Removed") if line.context else None


@words_for("game.suggestion_rejected", kind="games", outcomes=SAID_NO)
def suggestion_rejected(line: Line) -> Words | None:
    refused = line.facts.get("refused_game", {}).get("name")
    subject = line.subject

    if refused is None or subject is None:
        return None

    # A refused possibility changes nothing about a game that the recording has already.
    stays = f"It stays in {NO_GAME}." if line.name_of("recording") and not line.name_of("game") else None

    return Words(f"Said {subject} isn’t {refused}", stays, f"Said it isn’t {refused}")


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


@words_for("game.alias_rejected", kind="games", outcomes=SAID_NO)
def alias_rejected(line: Line) -> Words | None:
    state = line.change("state")

    return _alias(
        line,
        "Said {game} and {alias} are different games",
        "Said {alias} is a different game",
        "Runback had suggested to join them." if state and state[0] == "suggested" else None,
    )


@words_for("recordings.reviewed", kind="games")
def recordings_reviewed(line: Line) -> Words | None:
    items = line.decided(lambda item: "reviewed_at" in item.changes)
    subject = counted(len(items), "recording") if len(items) > 1 else items[0].subject if items else None

    if subject is None:
        return None

    answers = [item.facts.get("answer") for item in items]
    # Only when all of them have one: the line is about all of them.
    games = names_of_all(items, "game")
    detail = f"{listed(games)}." if games else None

    if all(answer == "confirmed" for answer in answers):
        return Words(f"Confirmed the game of {subject}", detail, "Confirmed the game")

    if all(answers):
        return Words(f"Answered for {subject}", detail, "Answered while it was new")

    # Without an answer about its game a recording is only taken off the list.
    return Words(f"Looked at {subject}", "New recordings.", "Looked at while it was new")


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


def _place_ids(line: Line) -> tuple[str | None, str | None] | None:
    """The playthrough a recording was in and the one it is in now, or None when its place didn't change.

    One that Runback had only suggested is not in the place of before, but in a note beside it.
    """
    place = line.change("own_place")

    if place is None:
        return None

    before, after = ((side or {}).get("playthrough_id") for side in place)
    suggested = line.change("earlier_playthrough")

    return before or (suggested[0] if suggested else None), after


def _came_from_elsewhere(line: Line) -> bool:
    places = _place_ids(line)

    return places is not None and places[1] is not None and places[0] != places[1]


def _is_own_change(line: Line) -> bool:
    """Not a recording that only got another number because of the others."""
    places = _place_ids(line)

    return line.event.target_type != "recording" or places is None or places[0] != places[1]


@words_for("playthroughs.organised", kind="playthroughs")
def organised(line: Line) -> Words | None:
    game = line.name_of("game") or (line.event.target_label if line.event.target_type == "game" else None)
    owner = f"{game}’s playthroughs" if game else "playthroughs"
    own = line.decided(_is_own_change)

    if len(own) == 1:
        # The most common save: one change, which then is the event itself, or has only new numbers beside it.
        return _one_playthrough_change(own[0])

    if not own:
        return Words(f"Changed the order in {owner}", None, "Changed the order")

    return Words(f"{len(own)} changes to {owner}", "Saved together.", f"{len(own)} changes")


def _one_playthrough_change(line: Line) -> Words | None:
    said = _moved_recording(line) if line.event.target_type == "recording" else _changed_playthrough(line)

    return None if said is None else Words(said[0], after_game(line, None), said[1])


def _moved_recording(line: Line) -> tuple[str, str] | None:
    """The sentence, and the one in the history of the recording."""
    places = _place_ids(line)
    subject = line.subject

    if places is None or subject is None:
        return None

    before, after = (line.named("playthrough", item) if item else None for item in places)

    # An older event doesn't hold the names.
    if (places[0] and before is None) or (places[1] and after is None):
        return None

    if before and before == after and places[0] == places[1]:
        return f"Changed the order of {before}", "Changed its place in the order"

    if before and after:
        return f"Moved {subject} from {before} to {after}", f"Moved from {before} to {after}"

    if after:
        return f"Grouped {subject} under {after}", f"Put in {after}"

    return (f"Took {subject} out of {before}", f"Taken out of {before}") if before else None


def _changed_playthrough(line: Line) -> tuple[str, str] | None:
    name = line.event.target_label
    used = line.change("active")
    renamed = line.change("title")
    origin = line.change("origin")

    if name is None:
        return None

    if used:
        return (f"Made the playthrough {name}", "Made") if used[1] else (f"Ungrouped {name}", "Ungrouped")

    if renamed:
        return f"Renamed {renamed[0]} to {renamed[1]}", f"Renamed from {renamed[0]}"

    if origin and origin[1] == "owner":
        return f"Confirmed the playthrough {name}", "Confirmed"

    if line.change("position"):
        return f"Changed the place of {name} among the playthroughs", "Changed its place"

    return None


@words_for("playthrough.recordings_added", kind="playthroughs")
def recordings_added(line: Line) -> Words | None:
    added = line.decided(_came_from_elsewhere)
    places = [places for item in added if (places := _place_ids(item))]

    if not places:
        return None

    first = added[0]
    name = first.named("playthrough", places[0][1])
    subject = first.subject if len(added) == 1 else counted(len(added), "recording")

    if name is None or subject is None:
        return None

    return Words(
        f"Grouped {subject} under {name}",
        after_game(line, _places_before(added, places)),
        f"Grouped {counted(len(added), 'recording')} here",
    )


def _places_before(added: list[Line], places: list[tuple[str | None, str | None]]) -> str | None:
    had_one = [(item, before) for item, (before, _) in zip(added, places, strict=True) if before]

    if not had_one:
        return "It had no playthrough before." if len(added) == 1 else "They had no playthrough before."

    names = [item.named("playthrough", before) for item, before in had_one]

    if len(had_one) < len(added) or None in names:
        return None

    return f"Before: {listed(list(dict.fromkeys(name for name in names if name)))}."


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


def _is_pair(line: Line) -> bool:
    return line.event.target_type == "copy_candidate"


def _pair(line: Line) -> tuple[str, str] | None:
    """The original and the copy of a decision about one pair."""
    original = line.facts.get("original", {}).get("name")
    copy = line.facts.get("copy", {}).get("name")

    return (original, copy) if original and copy else None


def _is_same_recording(line: Line) -> bool:
    """Whether the question was if both are one recording, and not if one is a piece of the other."""
    return line.facts.get("relation") == "same_timeline"


@words_for("copy.accepted", kind="dates-links")
def copies_confirmed(line: Line) -> Words | None:
    pairs = line.decided(_is_pair)
    are_all_same = all(_is_same_recording(pair) for pair in pairs)
    history = "Confirmed the same recording"

    if len(pairs) > 1:
        said = f"{len(pairs)} pairs"
        # A piece of another recording stays one of its own.
        title = f"Confirmed that {said} are the same recording" if are_all_same else f"Confirmed {said}"

        return Words(title, None, history if are_all_same else "Confirmed a pair")

    found = _pair(pairs[0]) if pairs else None

    if found is None:
        return None

    original, copy = found
    detail = after_game(pairs[0], None)

    if are_all_same:
        return Words(f"Confirmed that {original} and {copy} are the same recording", detail, history)

    return Words(f"Said {copy} is a part of {original}", detail, "Said it is a part of another")


@words_for("copy.rejected", kind="dates-links", outcomes=SAID_NO)
def copies_refused(line: Line) -> Words | None:
    pairs = line.decided(_is_pair)
    are_all_same = all(_is_same_recording(pair) for pair in pairs)
    history = "Said it is not the same recording"

    if len(pairs) > 1:
        said = f"{len(pairs)} pairs"
        title = f"Said that {said} are not the same recording" if are_all_same else f"Said no to {said}"

        return Words(title, None, history if are_all_same else "Said no to a pair")

    found = _pair(pairs[0]) if pairs else None

    if found is None:
        return None

    original, copy = found
    detail = after_game(pairs[0], None)

    if are_all_same:
        return Words(f"Said {copy} is not the same recording as {original}", detail, history)

    return Words(f"Said {copy} is not a part of {original}", detail, "Said it is not a part of another")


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


def _apart(offset_ms: int) -> str:
    """The offset is where the copy starts on the clock of the original."""
    if offset_ms == 0:
        return "They start together."

    seconds = f"{abs(offset_ms) / 1000:g}"
    unit = "second" if seconds == "1" else "seconds"

    return f"The copy starts {seconds} {unit} {'later' if offset_ms > 0 else 'earlier'}."


@words_for("copy.alignment_confirmed", kind="dates-links")
def alignment_confirmed(line: Line) -> Words | None:
    subject = line.event.target_label

    if subject is None:
        return None

    offset = line.change("offset_ms")
    detail = _apart(offset[1]) if offset and offset[1] is not None else None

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


@words_for("companion.rejected", kind="dates-links", outcomes=SAID_NO)
def link_refused(line: Line) -> Words | None:
    return _link(line, "Said {file} doesn’t belong to {name}", "Said it doesn’t belong to {name}")
