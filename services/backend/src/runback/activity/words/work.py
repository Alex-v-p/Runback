"""Work the owner asked for: one line, whose label and second line follow how it ended."""

from runback.activity.words.base import Line, Words, after_game, words_for


def _asked(line: Line, title: str, history: str) -> Words | None:
    file = line.subject

    if file is None:
        return None

    return Words(title.format(file), after_game(line, None), history)


@words_for("media.preview_requested", kind="preparing")
def preview_asked(line: Line) -> Words | None:
    return _asked(line, "Asked for a preview of {}", "Asked for a preview")


@words_for("media.full_check_requested", kind="preparing")
def full_check_asked(line: Line) -> Words | None:
    return _asked(line, "Asked to check all of {}", "Asked to check all of it")


# ---------------------------------------------------------------- how work ended (written by jobs)

# The sentence for work that failed, by the kind of job in `facts.work`.
FAILED_WORK = {
    "media.check": "Couldn’t open {}",
    "media.pictures": "Couldn’t finish the pictures of {}",
    "media.preview": "Couldn’t make the preview of {}",
    "media.full_check": "Couldn’t check all of {}",
    "media.save_frame": "Couldn’t keep a picture of {}",
    "documents.read": "Couldn’t read {}",
    "documents.recognise_text": "Couldn’t read the text of {}",
    "sources.scan": "The check of {} was not finished",
    "sources.compare": "Couldn’t compare {}",
}


def _work_on(line: Line) -> str:
    return line.subject or "a file"


@words_for("work.failed", kind="preparing")
def work_failed(line: Line) -> Words:
    title = FAILED_WORK.get(line.facts.get("work", ""), "Couldn’t finish the work on {}")

    # The saved summary holds the reason.
    return Words(title.format(_work_on(line)), line.event.summary)


@words_for("work.finished", kind="preparing")
def work_finished(line: Line) -> Words:
    return Words(f"Finished the work on {_work_on(line)}", line.event.summary)


@words_for("work.cancelled", kind="preparing")
def work_cancelled(line: Line) -> Words:
    return Words(f"Cancelled the work on {_work_on(line)}", after_game(line, None))


@words_for("work.retried", kind="preparing")
def work_tried_again(line: Line) -> Words:
    return Words(f"Tried the work on {_work_on(line)} again", after_game(line, None))
