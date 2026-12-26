"""Which game a file belongs to, judged from its folders and name. Pure rules without any game name.

Strength of a clue, strongest first:

1. The first folder inside a year folder is the game: that is how the archive is organised.
2. A folder inside a copies folder, when at least one of its files matches one original elsewhere.
3. A folder with the name of a game that is already in the library.

Anything else is at most a *candidate*: shown with its reason, and nobody's game until the owner says so.
A loose folder may be named after a capture tool or a mix of games, and a neighbour with a title says
nothing about this file.
"""

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Literal

from runback.core.names import name_key
from runback.games.titles import is_container_name, is_run_name

ClueKind = Literal[
    "year_folder",
    "copies_folder",
    "known_title",
    "main_picture",
    "other_version",
    "loose_folder",
    "file_name",
    "initials",
    "numeral",
    "folders_disagree",
    "possible_copy",
    "none",
]

CONFIDENCE: dict[ClueKind, float] = {
    "year_folder": 0.9,
    "copies_folder": 0.8,
    "other_version": 0.8,
    "main_picture": 0.8,
    "known_title": 0.7,
    "possible_copy": 0.5,
    "file_name": 0.4,
    "folders_disagree": 0.4,
    "initials": 0.3,
    "numeral": 0.3,
    "loose_folder": 0.2,
}


@dataclass(frozen=True)
class TitleClue:
    """`sure`: enough to file the recording under this title as a suggestion."""

    title: str | None
    kind: ClueKind
    sure: bool
    reason: str
    # How many folders deep the title is, counted inside the dataset.
    depth: int | None = None
    # A second title that a deeper folder names, when the folders disagree.
    other_title: str | None = None


NO_CLUE = TitleClue(None, "none", False, "No folder or file name says which game this is.")


def read_folders(
    folders: tuple[str, ...],
    *,
    in_year_folder: bool,
    is_known_title: Callable[[str], bool],
    copies_folder_titles: Collection[tuple[str, str]] = (),
    main_picture_text: str | None = None,
) -> TitleClue:
    """The best title among the folders, top first.

    `copies_folder_titles`: the (top folder, title folder) pairs of this dataset that count as clue 2.
    `main_picture_text`: text that stays on screen in the recording itself, once pictures are read.
    Never pass speech, or text from a window or a background video.
    """
    named = [
        (depth, folder)
        for depth, folder in enumerate(folders)
        # "World of ..." can be a title, but only where the title belongs.
        if not is_container_name(folder) and ((in_year_folder and depth == 0) or not is_run_name(folder))
    ]

    if not named:
        return NO_CLUE

    if in_year_folder and named[0][0] == 0:
        return _year_folder_clue(named, is_known_title)

    if not in_year_folder and len(folders) > 1 and (folders[0], folders[1]) in copies_folder_titles:
        reason = f"The folder “{folders[1]}” holds copies, and other files in it match originals elsewhere."
        return TitleClue(folders[1], "copies_folder", True, reason, depth=1)

    for depth, folder in reversed(named):
        if is_known_title(folder):
            reason = f"The folder “{folder}” has the name of a game in your library."
            return TitleClue(folder, "known_title", True, reason, depth=depth)

    depth, folder = named[-1]

    if main_picture_text is not None and name_key(folder) in name_key(main_picture_text):
        reason = f"The folder is called “{folder}”, and the recording itself shows that name."
        return TitleClue(folder, "main_picture", True, reason, depth=depth)

    reason = f"The folder is called “{folder}”, but nothing else confirms that this is the game."

    return TitleClue(folder, "loose_folder", False, reason, depth=depth)


def _year_folder_clue(named: list[tuple[int, str]], is_known_title: Callable[[str], bool]) -> TitleClue:
    _, title = named[0]

    for _, deeper in named[1:]:
        if is_known_title(deeper) and name_key(deeper) != name_key(title):
            reason = f"The folder “{title}” and the folder “{deeper}” inside it name different games."
            return TitleClue(title, "folders_disagree", False, reason, depth=0, other_title=deeper)

    return TitleClue(title, "year_folder", True, f"It is in the folder “{title}” of its year.", depth=0)
