"""Which files may show the same recording. Pure: works on names, folders and lengths only.

Nothing here confirms a copy. An equal name and length are not proof either: two runs can both have a
"Session 7" of the same length. A pair is suggested only when the folders also say that one file was
made from the other:

- *version folder*: the copy lies in a folder below the original, which is not a run of its own;
- *copies folder*: the copy lies in a top folder whose videos are mostly in folders of its own,
  outside any year folder, and the original lies elsewhere.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from runback.core.names import name_key
from runback.games.titles import is_run_name

FolderRelation = Literal["version_folder", "copies_folder"]

# Two encodes of one recording differ by a few frames. Longer recordings may drift a little more.
MIN_TOLERANCE_MS = 1000
TOLERANCE_PART = 0.0005


@dataclass(frozen=True)
class VideoFile:
    key: UUID
    root: UUID
    # The folders inside the dataset, top first.
    folders: tuple[str, ...]
    stem: str
    duration_ms: int | None
    in_year_folder: bool


@dataclass(frozen=True)
class CopySuggestion:
    original: UUID
    copy: UUID
    relation: Literal["same_timeline", "excerpt"]
    folder_relation: FolderRelation
    difference_ms: int
    # The copy fits more than one original, so only the owner or the pictures can tell.
    ambiguous: bool = False


def same_length(first_ms: int, second_ms: int) -> bool:
    tolerance = max(MIN_TOLERANCE_MS, round(max(first_ms, second_ms) * TOLERANCE_PART))

    return abs(first_ms - second_ms) <= tolerance


def find_copies(
    videos: Iterable[VideoFile], rejected: frozenset[frozenset[UUID]] = frozenset()
) -> list[CopySuggestion]:
    """The order of `videos` does not matter. `rejected` holds pairs of keys the owner refused."""
    all_videos = list(videos)
    ordinary_tops = _ordinary_top_folders(all_videos)
    by_stem: dict[str, list[VideoFile]] = defaultdict(list)

    for video in all_videos:
        by_stem[name_key(video.stem)].append(video)

    # Keyed by the pair: the same bytes can lie in several places.
    found: dict[tuple[UUID, UUID], CopySuggestion] = {}

    for group in by_stem.values():
        for copy in group:
            for suggestion in _originals_of(copy, group, ordinary_tops, rejected):
                found.setdefault((suggestion.original, suggestion.copy), suggestion)

    originals: dict[UUID, set[UUID]] = defaultdict(set)

    for suggestion in found.values():
        if suggestion.relation == "same_timeline":
            originals[suggestion.copy].add(suggestion.original)

    return [
        CopySuggestion(
            suggestion.original,
            suggestion.copy,
            suggestion.relation,
            suggestion.folder_relation,
            suggestion.difference_ms,
            ambiguous=len(originals[suggestion.copy]) > 1,
        )
        for suggestion in found.values()
        # Two versions in each other's folders: keep one direction.
        if (suggestion.copy, suggestion.original) not in found
        or str(suggestion.original) < str(suggestion.copy)
    ]


def _ordinary_top_folders(videos: list[VideoFile]) -> set[tuple[UUID, str]]:
    """Top folders of recordings: at least half of their videos lie directly in them."""
    direct: Counter[tuple[UUID, str]] = Counter()
    nested: Counter[tuple[UUID, str]] = Counter()

    for video in videos:
        if video.folders:
            counter = direct if len(video.folders) == 1 else nested
            counter[(video.root, video.folders[0])] += 1

    return {top for top, count in direct.items() if count >= nested[top]}


def _originals_of(
    copy: VideoFile,
    group: list[VideoFile],
    ordinary_tops: set[tuple[UUID, str]],
    rejected: frozenset[frozenset[UUID]],
) -> list[CopySuggestion]:
    same: list[CopySuggestion] = []
    longer: list[CopySuggestion] = []

    if copy.duration_ms is None:
        return []

    for original in group:
        if original.key == copy.key or original.duration_ms is None:
            continue

        if frozenset({original.key, copy.key}) in rejected:
            continue

        relation = _folder_relation(original, copy, ordinary_tops)

        if relation is None:
            continue

        difference = copy.duration_ms - original.duration_ms

        if same_length(original.duration_ms, copy.duration_ms):
            same.append(CopySuggestion(original.key, copy.key, "same_timeline", relation, difference))
        elif difference < 0:
            longer.append(CopySuggestion(original.key, copy.key, "excerpt", relation, difference))

    # With several longer files of the same name, the name says nothing about which one it is from.
    if not same and len({suggestion.original for suggestion in longer}) == 1:
        return longer

    return same


def _folder_relation(
    original: VideoFile, copy: VideoFile, ordinary_tops: set[tuple[UUID, str]]
) -> FolderRelation | None:
    depth = len(original.folders)

    if (
        original.root == copy.root
        and depth > 0
        and len(copy.folders) > depth
        and copy.folders[:depth] == original.folders
    ):
        extra_folders = copy.folders[depth:]
        return None if any(is_run_name(folder) for folder in extra_folders) else "version_folder"

    if copy.in_year_folder or len(copy.folders) < 2 or is_run_name(copy.folders[1]):
        return None

    top = (copy.root, copy.folders[0])
    original_top = (original.root, original.folders[0] if original.folders else "")

    if top in ordinary_tops or top == original_top:
        return None

    return "copies_folder"
