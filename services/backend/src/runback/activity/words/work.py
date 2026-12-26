"""Work the owner asked for: one line, whose label and second line follow how it ended."""

from runback.activity.models import Outcome
from runback.activity.words.base import Line, Words, after_game, words_for

# Pending since asking is only the start of the work.
ASKED: tuple[Outcome, ...] = ("pending", "succeeded")


def _asked(line: Line, title: str, history: str) -> Words | None:
    file = line.subject

    if file is None:
        return None

    return Words(title.format(file), after_game(line, None), history)


@words_for("media.preview_requested", kind="preparing", outcomes=ASKED)
def preview_asked(line: Line) -> Words | None:
    return _asked(line, "Asked for a preview of {}", "Asked for a preview")


@words_for("media.full_check_requested", kind="preparing", outcomes=ASKED)
def full_check_asked(line: Line) -> Words | None:
    return _asked(line, "Asked to check all of {}", "Asked to check all of it")


# ---------------------------------------------------------------- how work ended (written by jobs)

# What the work makes, by the kind of job in `facts.work`: with the name of what it is about, and without.
WORK = {
    "media.check": ("the first look at {}", "the first look at a video"),
    "media.pictures": ("the pictures of {}", "the pictures of a video"),
    "media.preview": ("the preview of {}", "the preview of a video"),
    "media.full_check": ("the full check of {}", "the full check of a video"),
    "media.save_frame": ("a picture from {}", "a picture from a video"),
    "documents.read": ("reading {}", "reading a document"),
    "documents.draw_pictures": ("the pictures of {}", "the pictures of a document"),
    "documents.recognise_text": ("reading the text in {}", "reading the text in a document"),
    "sources.scan": ("the check of {}", "the check of your sources"),
    "sources.compare": ("comparing {} with another file", "comparing two files"),
    "games.check_alignment": ("comparing the versions of {}", "comparing two versions of a recording"),
}
# Work of Runback itself, which is about no file or source.
OWN_WORK = {
    "sources.check_reachability": "looking whether your sources can be reached",
    "games.refresh": "looking for games and playthroughs",
    "media.clean_cache": "cleaning up Runback’s own storage",
    "media.retry_checks": "looking again at videos that could not be checked",
    "documents.catch_up": "looking for documents to read",
    "jobs.clean_up": "cleaning up finished work",
}
SOME_WORK = "some work"


def _work(line: Line) -> str:
    """The work in words. An unknown kind and a missing name are never filled in with a guess."""
    kind = line.facts.get("work", "")

    if kind in OWN_WORK:
        return OWN_WORK[kind]

    if kind == "sources.scan":
        name = _source_and_year(line)
    else:
        name = line.name_of("file") or line.name_of("recording") or _label_of_file(line)

    if kind in WORK:
        with_name, without_name = WORK[kind]

        return without_name if name is None else with_name.format(name)

    return SOME_WORK if name is None else f"the work on {name}"


def _label_of_file(line: Line) -> str | None:
    is_file = line.event.target_type in ("content", "entry", "saved_frame", "recording")

    return line.event.target_label if is_file else None


def _source_and_year(line: Line) -> str | None:
    source = line.name_of("source")
    year = line.name_of("year")

    return " ".join(name for name in (source, year if year != source else None) if name) or None


@words_for("work.failed", kind="preparing", outcomes=("failed",))
def work_failed(line: Line) -> Words:
    work = _work(line)

    if line.facts.get("work") == "sources.scan":
        return Words(f"{work[0].upper()}{work[1:]} was not finished")

    return Words(f"Couldn’t finish {work}", after_game(line, None))


@words_for("work.finished", kind="preparing")
def work_finished(line: Line) -> Words:
    return Words(f"Finished {_work(line)}", after_game(line, None))


@words_for("work.cancelled", kind="preparing", outcomes=("cancelled",))
def work_cancelled(line: Line) -> Words:
    return Words(f"Stopped {_work(line)}", after_game(line, None))


@words_for("work.retried", kind="preparing", outcomes=("pending",))
def work_tried_again(line: Line) -> Words:
    return Words(f"Started {_work(line)} again", after_game(line, None))
