"""Bookmarks, notes, pictures, saved searches and hiding."""

from runback.activity.words.base import Line, Words, after_game, clock_text, counted, listed, words_for

WHOLE_PLAYTHROUGH = "About the whole playthrough."


def _place(line: Line) -> str | None:
    """Where a bookmark sits: a second, a page, or nothing for a whole file."""
    if (position := line.facts.get("position_ms")) is not None:
        return f"at {clock_text(position)}"

    if (page := line.facts.get("page_number")) is not None:
        return f"on page {page}"

    return None


def _bookmark_name(line: Line) -> str | None:
    before, after = line.change("title") or (None, None)

    return after or before or line.event.target_label


def _bookmark(line: Line, verb: str, preposition: str) -> Words | None:
    file = line.name_of("file")

    if file is None:
        return None

    name = _bookmark_name(line)
    place = _place(line)
    said = " ".join(part for part in (f"“{name}”" if name else None, place) if part)

    return Words(
        f"{verb} a bookmark {preposition} {file}",
        after_game(line, f"{said[0].upper()}{said[1:]}." if said else None),
        f"{verb} a bookmark {place}" if place else f"{verb} a bookmark",
    )


@words_for("bookmark.added", kind="bookmarks-notes")
def bookmark_added(line: Line) -> Words | None:
    is_whole_file = "position_ms" in line.facts and line.facts["position_ms"] is None
    is_whole_file |= "page_number" in line.facts and line.facts["page_number"] is None
    file = line.name_of("file")

    if is_whole_file and file:
        name = _bookmark_name(line)

        return Words(
            f"Saved {file} to bookmarks",
            after_game(line, f"“{name}”." if name else None),
            "Saved to bookmarks",
        )

    return _bookmark(line, "Added", "in")


@words_for("bookmark.changed", kind="bookmarks-notes")
def bookmark_changed(line: Line) -> Words | None:
    return _bookmark(line, "Changed", "in")


@words_for("bookmark.removed", kind="bookmarks-notes")
def bookmark_removed(line: Line) -> Words | None:
    return _bookmark(line, "Removed", "from")


@words_for("bookmark.restored", kind="bookmarks-notes")
def bookmark_restored(line: Line) -> Words | None:
    return _bookmark(line, "Brought back", "in")


def _several_bookmarks(line: Line, verb: str) -> Words:
    number = len(line.changes.get("bookmark_ids", [])) or line.count
    files = line.part_names("file")
    title = f"{verb} {counted(number, 'bookmark')}"

    return Words(title, f"In {listed(files)}." if files else None, title)


@words_for("bookmarks.added", kind="bookmarks-notes")
def bookmarks_added(line: Line) -> Words:
    return _several_bookmarks(line, "Added")


@words_for("bookmarks.removed", kind="bookmarks-notes")
def bookmarks_removed(line: Line) -> Words:
    return _several_bookmarks(line, "Removed")


def _note(line: Line, verb: str, preposition: str) -> Words | None:
    """A note about a recording or file, or the one about a whole playthrough."""
    history = {"Wrote": "Wrote a note", "Changed": "Changed your note", "Removed": "Removed your note"}.get(
        verb, "Brought back your note"
    )
    object_words = "a note" if verb == "Wrote" else "your note"
    about_playthrough = line.name_of("file") is None and line.name_of("recording") is None

    if about_playthrough:
        playthrough = line.name_of("playthrough") or line.event.target_label

        if playthrough is None:
            return None

        joiner = {"Wrote": "for", "Removed": "from"}.get(verb, "on")

        return Words(
            f"{verb} {object_words} {joiner} {playthrough}",
            after_game(line, WHOLE_PLAYTHROUGH),
            history,
        )

    subject = line.subject

    if subject is None:
        return None

    return Words(
        f"{verb} {object_words} {preposition} {subject}",
        after_game(line, "About the whole recording." if line.name_of("recording") else None),
        history,
    )


@words_for("note.added", kind="bookmarks-notes")
def note_added(line: Line) -> Words | None:
    return _note(line, "Wrote", "for")


@words_for("note.changed", kind="bookmarks-notes")
def note_changed(line: Line) -> Words | None:
    return _note(line, "Changed", "in")


@words_for("note.removed", kind="bookmarks-notes")
def note_removed(line: Line) -> Words | None:
    return _note(line, "Removed", "from")


@words_for("note.restored", kind="bookmarks-notes")
def note_restored(line: Line) -> Words | None:
    return _note(line, "Brought back", "in")


def _picture(line: Line, title: str, history: str) -> Words | None:
    at = line.change("at_ms")
    position = line.changes.get("at_ms") if at is None else at[1]
    file = line.subject

    if file is None or not isinstance(position, int):
        return None

    time = clock_text(position)

    return Words(
        title.format(file=file, time=time), after_game(line, f"At {time}."), history.format(time=time)
    )


@words_for("media.frame_saved", kind="bookmarks-notes")
def picture_kept(line: Line) -> Words | None:
    return _picture(line, "Kept a picture of {file}", "Kept a picture at {time}")


@words_for("media.frame_downloaded", kind="bookmarks-notes")
def picture_downloaded(line: Line) -> Words | None:
    return _picture(line, "Downloaded a frame of {file} at {time}", "Downloaded a frame at {time}")


@words_for("media.frame_removed", kind="bookmarks-notes")
def picture_removed(line: Line) -> Words | None:
    return _picture(line, "Removed a kept picture of {file}", "Removed the picture at {time}")


@words_for("media.frame_restored", kind="bookmarks-notes")
def picture_restored(line: Line) -> Words | None:
    return _picture(line, "Put back a kept picture of {file}", "Put back the picture at {time}")


def _saved_search(line: Line, verb: str) -> Words | None:
    name = line.event.target_label

    if name is None:
        return None

    return Words(f"{verb} the search “{name}”", None, verb)


@words_for("saved_search.added", kind="searches")
def search_saved(line: Line) -> Words | None:
    return _saved_search(line, "Saved")


@words_for("saved_search.changed", kind="searches")
def search_changed(line: Line) -> Words | None:
    renamed = line.change("name")

    if renamed and "search_changed" not in line.changes:
        before, after = renamed

        return Words(f"Renamed the search “{before}” to “{after}”", None, f"Renamed from “{before}”")

    return _saved_search(line, "Changed")


@words_for("saved_search.removed", kind="searches")
def search_deleted(line: Line) -> Words | None:
    return _saved_search(line, "Deleted")


@words_for("saved_search.restored", kind="searches")
def search_restored(line: Line) -> Words | None:
    return _saved_search(line, "Brought back")


def _hiding(line: Line, title: str, history: str) -> Words | None:
    subject = f"{line.count} files" if line.count > 1 else line.subject

    if subject is None:
        return None

    detail = after_game(line, "The file isn’t touched.") if line.count == 1 else "The files aren’t touched."

    return Words(title.format(subject), detail, history)


@words_for("file.hidden", kind="hidden")
def hidden(line: Line) -> Words | None:
    return _hiding(line, "Hid {} from the library", "Hid it from the library")


@words_for("file.shown", kind="hidden")
def shown(line: Line) -> Words | None:
    return _hiding(line, "Showed {} in the library again", "Showed it in the library again")
