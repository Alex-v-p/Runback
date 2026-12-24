"""What checks found on the NAS, sources and years, and the owner's answers about them."""

from typing import Any

from runback.activity.words.base import SAID_NO, Line, Words, after_game, counted, listed, words_for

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
    # The parts are the known files that something happened to. New files have none, so with those the games
    # are not known, and neither are they when one of the files has no game.
    games = [name for name in line.parts.games if name is not None]

    if line.changes["added"] or None in line.parts.games:
        games = []

    return Words(title, f"From {listed(games)}." if games else None)


@words_for("scan.stopped", kind="found-files", outcomes=("cancelled",))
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
    # Otherwise the saved summary tells that its bytes were not read yet.
    if line.changes.get("is_same_file") is not True:
        return None

    return _file_news(line, "{} is back in its folder", "Back in its folder")


@words_for("file.replaced", kind="found-files")
def file_replaced(line: Line) -> Words | None:
    shown = "It is no longer hidden." if line.changes.get("was_hidden") else None

    return _file_news(line, "{} holds another file now", "Replaced by another file", shown)


@words_for("file.moved", kind="found-files")
def file_moved(line: Line) -> Words | None:
    path = line.change("path")

    if path is None:
        return None

    old_folder, _, old_name = path[0].rpartition("/")
    new_folder, _, new_name = path[1].rpartition("/")
    source = line.change("source_id")

    if old_folder != new_folder or (source and source[0] != source[1]):
        done, history = "moved", "Moved to another folder"
        done = done if old_name == new_name else "moved and renamed"
    elif source:
        done, history = "renamed", "Renamed on the NAS"
    else:
        # The same folder, but of which source was not saved.
        done, history = "moved or renamed", "Moved or renamed"

    return _file_news(line, f"{{}} was {done}", history, f"Was at {path[0]}.")


# ---------------------------------------------------------------- answers about files


def _match_count(line: Line) -> int:
    return line.facts.get("count") or len(line.changes.get("match_ids", []))


@words_for("match.accepted", kind="found-files")
def move_confirmed(line: Line) -> Words | None:
    number = _match_count(line)
    files = line.facts.get("files", [])

    if number > 1:
        # Each file that really went to its new place has a part.
        done = "moved" if line.parts.count == number else "are the same as others"

        return Words(f"Said {number} files {done}", None, "Said it is the same file")

    if not files:
        return None

    done = "moved" if line.parts.count else "is the same file as another"

    return Words(f"Said {files[0]['name']} {done}", None, "Said it is the same file")


@words_for("match.rejected", kind="found-files", outcomes=SAID_NO)
def move_refused(line: Line) -> Words | None:
    number = _match_count(line)
    files = line.facts.get("files", [])
    history = "Said it is another file"

    if number > 1:
        return Words(f"Said {number} files are not the same as others", None, history)

    if len(files) != 2:
        return None

    first, second = (file["name"] for file in files)

    # A moved file mostly keeps its name.
    if first == second:
        return Words(f"Said that two files called {first} are different", None, history)

    return Words(f"Said {second} is not the same file as {first}", None, history)


@words_for("match.decision_undone", kind="found-files")
def move_answer_undone(line: Line) -> Words | None:
    number = _match_count(line)
    files = line.facts.get("files", [])
    subject = f"{number} files" if number > 1 else files[0]["name"] if files else None

    if subject is None:
        return None

    return Words(
        f"Took back your answer about {subject}", stayed_after_undo(line), "Your answer was taken back"
    )


# What a carry-over can take along, by its names in the `changes` of both kinds of carry-over.
CARRIED = (
    ("bookmarks", ("moments", "pages")),
    ("notes", ("notes", "notes_on_both", "notes_on_recording")),
    ("place in the video", ("position",)),
    ("answers about the recording", ("rules", "fields")),
)


def _carried(moved: dict[str, Any]) -> list[str]:
    return [name for name, keys in CARRIED if any(moved.get(key) for key in keys)]


@words_for(
    "file.owner_data_carried_over",
    "file.carried_over",
    kind="dates-links",
    outcomes=("succeeded", "rejected"),
)
def carried_over(line: Line) -> Words | None:
    # The first action keeps what moved under `moved`, the second beside the rest.
    moved = line.changes.get("moved", line.changes)

    if not isinstance(moved, dict) or not any(key in moved for _, keys in CARRIED for key in keys):
        return None

    stayed = _what_did_not_come_along(line)
    carried = _carried(moved)

    # Decided by what moved: "Leave them" was saved as succeeded before a no had an outcome of its own.
    if not carried:
        return _file_news(
            line,
            "Left your marks and notes with the earlier version of {}",
            "Left your marks and notes with the earlier version",
            stayed,
        )

    what = f"Carried your {listed(carried)} over"

    return _file_news(line, f"{what} to the new version of {{}}", what, stayed)


def _what_did_not_come_along(line: Line) -> str | None:
    said = []

    if line.changes.get("stayed_on_recording"):
        said.append("Notes and answers for the whole recording stayed with the other files that show it.")

    if line.changes.get("pages_that_stayed"):
        said.append("Bookmarks on pages that you marked again stayed with the earlier version.")

    return " ".join(said) or None


@words_for("file.owner_data_carry_over_undone", "file.carry_over_undone", kind="dates-links")
def carry_over_taken_back(line: Line) -> Words | None:
    # Alone, the first of the two doesn't tell whether anything had been carried over.
    if line.event.action == "file.owner_data_carry_over_undone":
        return None

    return _file_news(line, "Took back the carry-over of {}", "Took back the carry-over")


def stayed_after_undo(line: Line) -> str | None:
    if line.changes.get("kept_on_new_version"):
        return "What you changed since stayed with the new version."

    if line.changes.get("kept_on_earlier_files"):
        return "What you changed since stayed with the earlier files."

    return None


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


# An absence lasts until the return; it was saved as failed before that.
@words_for("source.unavailable", "dataset.unavailable", kind="sources", outcomes=("pending", "failed"))
def away(line: Line) -> Words | None:
    place = _place(line)
    health = line.change("health")

    if place is None or health is None:
        return None

    match health[1]:
        case "denied":
            return Words(f"Runback isn’t allowed to read {place}")
        case "offline":
            return Words(f"{place} can’t be reached", "Names, pictures and notes stay visible.")
        case "unverified":
            # Reachable but empty, which is also how a share looks that is not mounted.
            return Words(f"{place} looks empty", "Names, pictures and notes stay visible.")
        case _:
            return None


@words_for("source.available", "dataset.available", kind="sources")
def back(line: Line) -> Words | None:
    place = _place(line)
    health = line.change("health")

    if place is None:
        return None

    if health and health[0] == "denied":
        return Words(f"{place} can be read again")

    return Words(f"{place} is back")


@words_for("scan.needs_confirmation", kind="sources", outcomes=("pending",))
def year_in_question(line: Line) -> Words | None:
    place = _place(line)
    gone = line.changes.get("gone")
    known = line.changes.get("known_files")

    if place is None or gone is None or known is None:
        return None

    # All known files can also be gone because another disk is there now.
    state = "looks empty" if line.facts.get("reason") == "empty" else "looks different"

    return Words(
        f"{place} {state}. Runback asks you to confirm",
        f"{gone} of its {counted(known, 'file')} not found.",
    )


@words_for("scan.confirmed", kind="sources", outcomes=("pending", "succeeded"))
def year_confirmed(line: Line) -> Words | None:
    place = _place(line)
    gone = line.facts.get("gone")

    if place is None or gone is None:
        return None

    title = (
        f"Confirmed that {place} is empty"
        if line.facts.get("reason") == "empty"
        else f"Confirmed the change of {place}"
    )

    return Words(title, f"{counted(gone, 'file')} no longer there.")
