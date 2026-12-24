"""What checks found on the NAS, sources and years, and the owner's answers about them."""

from runback.activity.words.base import Line, Words, after_game, counted, listed, words_for

SEEN_ON_THE_NAS = "It is something Runback saw on your NAS, not a change."

# The counts of a check, in the order of the sentence.
CHECK_COUNTS = (("added", "new"), ("changed", "changed"), ("missing", "no longer there"), ("moved", "moved"))


@words_for("scan.finished", kind="found-files")
def check_finished(line: Line) -> Words | None:
    source = line.event.target_label

    if source is None or "added" not in line.changes:
        return None

    counts = [f"{line.changes[name]} {word}" for name, word in CHECK_COUNTS if line.changes.get(name)]
    title = f"{source} was checked: {', '.join(counts)}" if counts else f"{source} was checked"
    games = line.part_names("game")

    return Words(title, f"From {listed(games)}." if games else None)


@words_for("scan.stopped", kind="found-files")
def check_stopped(line: Line) -> Words:
    checked = line.event.target_label or "everything"
    years = line.facts.get("years", [])
    read = [year["name"] for year in years if year.get("read")]
    unread = [year["name"] for year in years if not year.get("read")]
    said = []

    if read:
        said.append(f"Read: {listed(read)}.")

    if unread:
        said.append(f"Not read: {listed(unread)}.")

    return Words(f"Stopped the check of {checked}", " ".join(said) or None)


def _file_news(line: Line, title: str, history: str, detail: str | None = None) -> Words | None:
    subject = line.name_of("file") or line.event.target_label

    if subject is None:
        return None

    return Words(title.format(subject), after_game(line, detail), history)


@words_for("file.missing", kind="found-files")
def file_missing(line: Line) -> Words | None:
    return _file_news(line, "{} is no longer in its folder", "No longer in its folder")


@words_for("file.returned", kind="found-files")
def file_returned(line: Line) -> Words | None:
    # The saved summary tells whether the bytes were read already, which no other field does.
    return None


@words_for("file.replaced", kind="found-files")
def file_replaced(line: Line) -> Words | None:
    shown = "It is no longer hidden." if line.changes.get("was_hidden") else None

    return _file_news(line, "{} holds another file now", "Replaced by another file", shown)


@words_for("file.moved", kind="found-files")
def file_moved(line: Line) -> Words | None:
    path = line.change("path")

    if path is None:
        return None

    return _file_news(line, "{} was moved or renamed", "Moved to another folder", f"Was at {path[0]}.")


# ---------------------------------------------------------------- answers about files


def _match_subject(line: Line) -> str | None:
    number = line.facts.get("count") or len(line.changes.get("match_ids", []))

    if number > 1:
        return f"{number} files"

    files = line.facts.get("files", [])

    return files[0]["name"] if files else None


@words_for("match.accepted", kind="found-files")
def move_confirmed(line: Line) -> Words | None:
    subject = _match_subject(line)

    if subject is None:
        return None

    return Words(f"Said {subject} moved", None, "Said it is the same file")


@words_for("match.rejected", kind="found-files")
def move_refused(line: Line) -> Words | None:
    subject = _match_subject(line)

    if subject is None:
        return None

    said = f"{subject} are new" if subject.endswith(" files") else f"{subject} is a new file"

    return Words(f"Said {said}", None, "Said it is new")


@words_for("match.decision_undone", kind="found-files")
def move_answer_undone(line: Line) -> Words | None:
    subject = _match_subject(line)

    if subject is None:
        return None

    kept = line.changes.get("kept_on_earlier_files")
    detail = "What you changed since stayed with the earlier files." if kept else None

    return Words(f"Took back your answer about {subject}", detail, "Your answer was taken back")


@words_for("file.owner_data_carried_over", "file.carried_over", kind="dates-links")
def carried_over(line: Line) -> Words | None:
    if line.event.outcome == "rejected":
        return _file_news(
            line,
            "Left your marks and notes with the earlier version of {}",
            "Left your marks and notes with the earlier version",
        )

    return _file_news(
        line,
        "Carried your marks and notes over to the new version of {}",
        "Carried your marks and notes over",
    )


@words_for("file.owner_data_carry_over_undone", "file.carry_over_undone", kind="dates-links")
def carry_over_taken_back(line: Line) -> Words | None:
    return _file_news(line, "Took back the carry-over of {}", "Took back the carry-over")


# ---------------------------------------------------------------- sources and years


def _place(line: Line) -> str | None:
    """A year by its own name, a source by the name it had."""
    if line.event.target_type == "dataset":
        return line.name_of("year") or line.event.target_label

    return line.event.target_label


@words_for("source.added", kind="sources")
def source_added(line: Line) -> Words | None:
    name = line.event.target_label

    return None if name is None else Words(f"{name} was added")


@words_for("source.renamed", kind="sources")
def source_renamed(line: Line) -> Words | None:
    renamed = line.change("display_name")

    return None if renamed is None else Words(f"{renamed[0]} is now called {renamed[1]}")


@words_for("source.removed", kind="sources")
def source_removed(line: Line) -> Words | None:
    name = line.event.target_label

    if name is None:
        return None

    return Words(f"Stopped using {name}", "Its files were not touched.")


@words_for("source.restored", kind="sources")
def source_restored(line: Line) -> Words | None:
    name = line.event.target_label

    return None if name is None else Words(f"Uses {name} again")


@words_for("source.unavailable", "dataset.unavailable", kind="sources")
def away(line: Line) -> Words | None:
    place = _place(line)
    health = line.change("health")

    if place is None:
        return None

    if health and health[1] == "denied":
        return Words(f"Runback isn’t allowed to read {place}")

    return Words(f"{place} can’t be reached", "Names, pictures and notes stay visible.")


@words_for("source.available", "dataset.available", kind="sources")
def back(line: Line) -> Words | None:
    place = _place(line)
    health = line.change("health")

    if place is None:
        return None

    if health and health[0] == "denied":
        return Words(f"{place} can be read again")

    return Words(f"{place} is back")


@words_for("scan.needs_confirmation", kind="sources")
def year_in_question(line: Line) -> Words | None:
    place = _place(line)
    gone = line.changes.get("gone")
    known = line.changes.get("known_files")

    if place is None or gone is None or known is None:
        return None

    state = "looks empty" if gone == known else "looks different"

    return Words(f"{place} {state}. Runback asks you to confirm", f"It had {counted(known, 'item')}.")


@words_for("scan.confirmed", kind="sources")
def year_confirmed(line: Line) -> Words | None:
    place = _place(line)
    gone = line.facts.get("gone")

    if place is None or gone is None:
        return None

    title = (
        f"Confirmed that {place} is empty"
        if gone == line.facts.get("known_files")
        else f"Confirmed the change of {place}"
    )

    return Words(title, f"{counted(gone, 'item')} no longer in their folder.")
