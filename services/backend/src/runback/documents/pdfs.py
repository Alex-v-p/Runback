"""Reading PDFs with Poppler: page count, title, text per page and page pictures."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from runback.documents.tools import ToolFailed, ToolStopped, ToolTimedOut, Warnings, run_limited

MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_TEXT_PAGES = 2000
MAX_PAGE_TEXT_CHARACTERS = 100_000
MAX_TITLE_CHARACTERS = 500

INFO_TIMEOUT_SECONDS = 30
TEXT_TIMEOUT_SECONDS = 180
RENDER_TIMEOUT_SECONDS = 60


class UnreadablePdf(Exception):
    """`state` is what `document_info` records: locked, damaged or unparsed."""

    def __init__(self, state: str, code: str, detail: str) -> None:
        super().__init__(code)

        self.state = state
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class PdfFacts:
    page_count: int
    title: str | None


def read_facts(path: Path, workdir: Path) -> PdfFacts:
    try:
        output = run_limited(
            ["pdfinfo", "-enc", "UTF-8", str(path)], workdir=workdir, timeout_seconds=INFO_TIMEOUT_SECONDS
        )
    except ToolFailed as error:
        if "Incorrect password" in error.message:
            raise UnreadablePdf("locked", "locked", "This PDF is protected with a password.") from error

        raise _damaged() from error
    except ToolStopped as error:
        raise _stopped() from error
    except ToolTimedOut as error:
        raise _too_slow() from error

    lines = output.split("\n")
    titles = [line.removeprefix("Title:") for line in lines if line.startswith("Title:")]
    # The last one: a title with line breaks could imitate the lines that follow it.
    page_counts = [line.removeprefix("Pages:").strip() for line in lines if line.startswith("Pages:")]

    if not page_counts or not page_counts[-1].isdigit() or int(page_counts[-1]) < 1:
        raise _damaged()

    title = _clean(titles[0])[:MAX_TITLE_CHARACTERS] if titles else ""

    return PdfFacts(page_count=int(page_counts[-1]), title=title or None)


def read_page_texts(path: Path, page_count: int, workdir: Path) -> dict[int, str]:
    """The embedded text by page number, for the pages that have any."""
    last_page = min(page_count, MAX_TEXT_PAGES)

    try:
        output = run_limited(
            ["pdftotext", "-enc", "UTF-8", "-f", "1", "-l", str(last_page), str(path), "-"],
            workdir=workdir,
            timeout_seconds=TEXT_TIMEOUT_SECONDS,
        )
    except ToolFailed as error:
        raise UnreadablePdf("unparsed", "text_failed", "The text of this PDF could not be read.") from error
    except ToolStopped as error:
        raise _stopped() from error
    except ToolTimedOut as error:
        raise _too_slow() from error

    # pdftotext ends every page with a form feed.
    pages = output.split("\f")[:last_page]
    texts = {number: tidy_text(text) for number, text in enumerate(pages, start=1)}

    # A stray mark is not text: such a page still goes to recognition.
    return {number: text for number, text in texts.items() if any(map(str.isalnum, text))}


def render_page(
    path: Path,
    page_number: int,
    *,
    longest_side: int,
    workdir: Path,
    accept_warnings: Callable[[Warnings], bool] | None = None,
) -> Path:
    """A PNG of one page. `longest_side` bounds the pixels, however large the page claims to be."""
    target = workdir / f"page-{page_number}"
    run_limited(
        [
            "pdftoppm",
            "-f",
            str(page_number),
            "-l",
            str(page_number),
            "-singlefile",
            "-scale-to",
            str(longest_side),
            "-png",
            str(path),
            str(target),
        ],
        workdir=workdir,
        timeout_seconds=RENDER_TIMEOUT_SECONDS,
        accept_warnings=accept_warnings,
    )
    picture = target.with_suffix(".png")

    if not picture.is_file():
        raise ToolFailed("no picture was written")

    return picture


def warning_kind(line: str) -> str:
    """A warning without its numbers, so that the same complaint about another page is equal."""
    return re.sub(r"\d+", "#", _clean(line))


def tidy_text(text: str) -> str:
    """Joins the lines of a paragraph, so that a phrase that wraps can still be found."""
    paragraphs = [_clean(paragraph) for paragraph in re.split(r"\n\s*\n", text)]
    joined = "\n".join(paragraph for paragraph in paragraphs if paragraph)

    return joined[:MAX_PAGE_TEXT_CHARACTERS]


def _clean(text: str) -> str:
    # PostgreSQL text cannot hold NUL.
    return " ".join(text.replace("\0", "").split())


def _damaged() -> UnreadablePdf:
    return UnreadablePdf("damaged", "damaged", "This PDF is damaged or incomplete.")


def _stopped() -> UnreadablePdf:
    return UnreadablePdf("unparsed", "stopped", "Reading this PDF takes too much memory or time.")


def _too_slow() -> UnreadablePdf:
    return UnreadablePdf("unparsed", "too_slow", "Reading this PDF takes too long, so it was stopped.")
