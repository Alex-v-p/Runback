"""Recognition on the folder names of the two share roots, over years and sources."""

import json

import pytest
from sqlalchemy import select

from runback.activity.service import OWNER
from runback.core.errors import Conflict
from runback.games.decisions import (
    CorrectionTarget,
    GameChoice,
    add_alias,
    correct_game,
    decide_alias,
    merge_games,
    refuse_candidate,
    remove_correction,
    rename_game,
)
from runback.games.models import GameAlias
from runback.games.pairs import AcceptedPair, accept_pairs
from runback.games.reading import get_game, list_games
from runback.games.refresh import refresh_library
from runback.games.schemas_reading import GameItem
from runback.games.totals import recorded_time_by_game
from runback.sources.models import Entry
from tests.conftest import FIXTURES
from tests.games.library import CannotUndo, Library, undo

RUN_A = "2024/Terraria/Run A"
RUN_B = "2025/Terraria/Run B"


@pytest.fixture
def share(library: Library) -> dict[str, Entry]:
    """The files by "source/path". Paths come from the manifest; its answers are not read."""
    manifest = json.loads((FIXTURES / "mixed-smb" / "manifest.json").read_text(encoding="utf-8"))

    for path in manifest["directories"]:
        source, _, inside = path.partition("/")
        library.source(source)

        if inside:
            library.folder(inside, source)

    files: dict[str, Entry] = {}

    for item in manifest["files"]:
        source, _, inside = item["path"].partition("/")
        # Every full recording lasts 32 s, so length alone would pair them all.
        seconds = 8 if inside.endswith(".mkv") else 32
        files[item["path"]] = library.file(inside, seconds=seconds, source=source)

    library.refresh()

    return files


def all_games(library: Library) -> list[GameItem]:
    return list_games(library.db, query=None, year=None, source_id=None, sort="title").items


def test_folders_of_one_game_come_together_over_all_years(library: Library, share: dict[str, Entry]):
    games = {game.title: game for game in all_games(library)}

    assert len(games) == 52
    assert sum(game.folders for game in games.values()) == 74
    assert (games["Minecraft"].folders, games["Minecraft"].recordings, games["Minecraft"].images) == (6, 1, 1)
    assert (games["Genshin"].folders, games["Genshin"].years) == (5, [2021, 2022, 2023, 2024, 2025])


def test_the_raw_spelling_stays_and_its_grouping_has_a_reason(library: Library, share: dict[str, Entry]):
    detail = get_game(library.db, library.game("Beat Saber").id)

    assert [folder.path for folder in detail.game_folders] == ["2019/Beat Saber", "2022/BeatSaber"]
    assert [(alias.alias, alias.state, alias.kind) for alias in detail.aliases] == [
        ("BeatSaber", "suggested", "same_name")
    ]


def test_similar_titles_stay_apart_without_a_suggestion(library: Library, share: dict[str, Entry]):
    for title in ("GuiltyGear", "GuiltyGearStrive", "MarioKart", "MarioKartWorld", "Persona5Royal"):
        detail = get_game(library.db, library.game(title).id)
        assert (detail.folders, detail.aliases) == (1, [])


def test_only_the_version_in_a_folder_below_is_a_possible_copy(library: Library, share: dict[str, Entry]):
    assert library.pairs() == {(f"{RUN_A}/Session 10.mp4", f"{RUN_A}/Mobile/Session 10.mp4")}


def test_a_loose_file_only_suggests_the_title_in_its_name(library: Library, share: dict[str, Entry]):
    (loose,) = [entry for path, entry in share.items() if path.endswith(".mkv")]
    recording = library.recording(loose)

    assert library.title(loose) is None
    assert library.candidates(loose) == ["Terraria"]
    assert recording.recorded_local is None
    assert (recording.date_evidence or {})["state"] == "conflict"
    assert len((recording.date_evidence or {})["clues"]) == 2


def test_an_open_copy_is_reported_as_possibly_counted_twice(library: Library, share: dict[str, Entry]):
    game_id = library.game("Terraria").id
    before = recorded_time_by_game(library.db)[game_id]
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    after = recorded_time_by_game(library.db)[game_id]

    assert (before.total_ms, before.maybe_twice_ms) == (128_000, 32_000)
    assert (after.total_ms, after.maybe_twice_ms) == (96_000, 0)


def test_run_folders_suggest_playthroughs(library: Library, share: dict[str, Entry]):
    from runback.games.reading import list_playthroughs

    found = list_playthroughs(library.db, library.game("Terraria").id)

    assert [(item.title, item.origin, item.recorded_time.recordings) for item in found] == [
        ("Run A", "suggested", 3),
        ("Run B", "suggested", 1),
    ]


# ---------------------------------------------------------------- titles and aliases


def test_a_spelling_can_be_split_off_merged_back_and_undone(library: Library, share: dict[str, Entry]):
    db = library.db
    spaced = library.folder("2019/Beat Saber", "Recordings-Archive")
    joined = library.folder("2022/BeatSaber", "Recordings-Archive")
    alias = db.scalars(select(GameAlias).where(GameAlias.alias == "BeatSaber")).one()

    split = decide_alias(db, alias.id, accept=False, actor=OWNER)
    refresh_library(db)
    assert (library.title(spaced), library.title(joined)) == ("Beat Saber", "BeatSaber")

    merge = merge_games(db, library.game("BeatSaber").id, library.game("Beat Saber").id, actor=OWNER)
    assert library.title(joined) == "Beat Saber"

    undo(db, merge.event_id)
    assert library.title(joined) == "BeatSaber"

    undo(db, split.event_id)
    refresh_library(db)
    assert library.title(joined) == "Beat Saber"


def test_a_renamed_game_keeps_its_folders(library: Library, share: dict[str, Entry]):
    db = library.db
    folder = library.folder("2024/Terraria")
    renamed = rename_game(db, library.game("Terraria").id, "My builds", actor=OWNER)
    refresh_library(db)

    assert library.title(folder) == "My builds"
    assert folder.relative_path == "2024/Terraria"

    undo(db, renamed.event_id)
    assert library.title(folder) == "Terraria"


def test_a_title_in_use_is_refused_with_nothing_changed(library: Library, share: dict[str, Entry]):
    with pytest.raises(Conflict) as error:
        rename_game(library.db, library.game("Terraria").id, "mine craft", actor=OWNER)

    assert error.value.code == "game_title_in_use"
    assert library.game("Terraria")


def test_an_alias_sends_other_folder_names_to_a_game(library: Library, share: dict[str, Entry]):
    added = add_alias(library.db, library.game("Terraria").id, "Dig and build", actor=OWNER)
    folder = library.folder("2026/Dig and build")
    library.refresh()
    assert library.title(folder) == "Terraria"

    undo(library.db, added.event_id)
    assert library.title(folder) == "Dig and build"


# ---------------------------------------------------------------- corrections


def correct(library: Library, scope: str, entry: Entry | None, title: str, pattern: str | None = None):
    target_id = () if entry is None else (library.recording(entry).id if scope == "recording" else entry.id,)
    target = CorrectionTarget(scope, target_id, pattern=pattern)  # type: ignore[arg-type]

    return correct_game(library.db, target, GameChoice(game_id=library.game(title).id), actor=OWNER)


def test_the_closest_correction_wins_whatever_the_order(library: Library, share: dict[str, Entry]):
    run = library.folder(RUN_A)
    file = share[f"Recordings/{RUN_A}/Session 2.mp4"]
    steps = [
        correct(library, "entry", file, "Peak"),
        correct(library, "folder", run, "Hades"),
        correct(library, "folder", library.folder("2024/Terraria"), "Skyrim"),
        correct(library, "pattern", None, "Yakuza", pattern="Session 2"),
    ]
    seen = [library.title(file)]

    for step in steps:
        remove_correction(library.db, step.rule_ids[0], actor=OWNER)
        seen.append(library.title(file))

    assert seen == ["Peak", "Hades", "Skyrim", "Yakuza", "Terraria"]


def test_the_newest_correction_wins_within_one_level(library: Library, share: dict[str, Entry]):
    file = share[f"Recordings/{RUN_A}/Session 2.mp4"]
    correct(library, "entry", file, "Peak")
    newest = correct(library, "recording", file, "Hades")
    assert library.title(file) == "Hades"

    undo(library.db, newest.event_id)
    assert library.title(file) == "Peak"


def test_files_of_one_recording_under_two_games_wait_for_the_owner(library: Library, share: dict[str, Entry]):
    original = share[f"Recordings/{RUN_A}/Session 10.mp4"]
    copy = share[f"Recordings/{RUN_A}/Mobile/Session 10.mp4"]
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    correct(library, "folder", library.folder(RUN_A), "Terraria")
    saved = correct(library, "folder", library.folder(f"{RUN_A}/Mobile"), "Minecraft")
    recording = library.recording(original)

    assert saved.conflicting_recordings == [recording.id]
    assert library.recording_title(original) is None
    assert (library.title(original), library.title(copy)) == ("Terraria", "Minecraft")
    assert len((recording.game_evidence or {})["options"]) == 2

    settled = correct(library, "recording", original, "Terraria")
    assert library.recording_title(copy) == "Terraria"

    undo(library.db, settled.event_id)
    assert library.recording_title(original) is None


def test_correcting_one_version_does_not_silently_move_the_recording(
    library: Library, share: dict[str, Entry]
):
    original = share[f"Recordings/{RUN_A}/Session 10.mp4"]
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    saved = correct(library, "folder", library.folder(f"{RUN_A}/Mobile"), "Minecraft")

    assert saved.conflicting_recordings == [library.recording(original).id]
    assert library.title(original) == "Terraria"


def test_a_correction_stays_with_the_version_it_was_made_for(library: Library, share: dict[str, Entry]):
    by_recording = share[f"Recordings/{RUN_B}/Session 2.mp4"]
    by_file = share["Recordings-Archive/2023/Minecraft/Session 2.mp4"]
    in_folder = share[f"Recordings/{RUN_A}/Session 2.mp4"]
    correct(library, "recording", by_recording, "Hades")
    correct(library, "entry", by_file, "Hades")
    correct(library, "folder", library.folder(RUN_A), "Peak")

    for entry in (by_recording, by_file, in_folder):
        library.replace_bytes(entry, seconds=50)

    library.refresh()

    assert library.title(by_recording) == "Terraria"
    assert library.title(by_file) == "Minecraft"
    assert library.title(in_folder) == "Peak"


def test_a_new_title_makes_a_game_and_undo_takes_it_away(library: Library, share: dict[str, Entry]):
    (loose,) = [entry for path, entry in share.items() if path.endswith(".mkv")]
    target = CorrectionTarget("entry", (loose.id,))
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    assert library.title(loose) == "Paper Summit"

    undo(library.db, saved.event_id)
    titles = {game.title for game in all_games(library)}

    assert library.title(loose) is None
    assert "Paper Summit" not in titles


def test_a_change_that_was_built_upon_cannot_be_undone_first(library: Library, share: dict[str, Entry]):
    first, second = (share[f"Recordings/{RUN}/Session 2.mp4"] for RUN in (RUN_A, RUN_B))
    target = CorrectionTarget("entry", (first.id,))
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    correct(library, "entry", second, "Paper Summit")

    with pytest.raises(CannotUndo):
        undo(library.db, saved.event_id)


def test_a_refused_candidate_does_not_return(library: Library, share: dict[str, Entry]):
    (loose,) = [entry for path, entry in share.items() if path.endswith(".mkv")]
    terraria = library.game("Terraria")
    refuse_candidate(
        library.db, library.recording(loose).id, game_id=terraria.id, title="Terraria", actor=OWNER
    )
    library.refresh()

    assert library.candidates(loose) == []


@pytest.mark.parametrize("title", ["Secret of Mana", "Cookie Token v1.5"])
def test_a_refused_title_without_a_game_may_look_like_a_secret(library: Library, title: str):
    """Outside a year folder a title stays a possibility, and the history checks names for credentials."""
    entry = library.file(f"{title}/take 1.mp4", seconds=60)
    library.refresh()
    assert library.candidates(entry) == [title]
    recording = library.recording(entry)
    saved = refuse_candidate(library.db, recording.id, game_id=None, title=title, actor=OWNER)
    library.refresh()
    assert library.candidates(entry) == []

    undo(library.db, saved.event_id)

    assert library.candidates(entry) == [title]


def test_a_pattern_that_looks_like_a_secret_is_accepted_and_undone(library: Library):
    entry = library.file("Token=5 take.mp4", seconds=60)
    library.refresh()
    target = CorrectionTarget("pattern", pattern="Token=5*")
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)
    assert library.title(entry) == "Paper Summit"

    undo(library.db, saved.event_id)

    assert library.title(entry) is None
