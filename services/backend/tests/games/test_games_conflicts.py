"""Every conflict case by itself. The app gets the observations only; what is expected is written here."""

import json
from typing import Any

import pytest

from runback.activity.service import OWNER
from runback.core.errors import Conflict
from runback.games.alignment import Sample, judge
from runback.games.decisions import (
    CorrectionTarget,
    GameChoice,
    ReviewItem,
    correct_game,
    review_recordings,
)
from runback.games.pairs import AcceptedPair, accept_pairs
from runback.games.recognition import read_folders
from runback.media.models import MediaProbe
from runback.sources.models import Entry
from tests.conftest import FIXTURES
from tests.games.library import Library, undo


def observations(case: str) -> list[dict[str, Any]]:
    cases = json.loads((FIXTURES / "structure" / "conflicts.json").read_text(encoding="utf-8"))
    (found,) = [item["observations"] for item in cases if item["case"] == case]

    return list(found)


def load(library: Library, case: str, *, backwards: bool = False) -> dict[str, Entry]:
    items = observations(case)
    files = {
        item["path"]: library.file(item["path"], seconds=item["probe_duration_s"], source="Loose")
        for item in (reversed(items) if backwards else items)
    }
    library.refresh()

    return files


def test_runs_that_share_a_number_and_length_stay_apart(library: Library):
    files = load(library, "Subseries share an episode number")

    assert library.pairs() == set()
    assert len({library.recording(entry).id for entry in files.values()}) == 2
    assert {library.title(entry) for entry in files.values()} == {None}
    assert all(library.candidates(entry) == ["GTA6"] for entry in files.values())


def test_an_abbreviated_folder_suggests_the_known_title_but_does_not_apply_it(library: Library):
    folder = library.folder("2024/Grand Theft Auto VI")
    files = load(library, "Subseries share an episode number")

    assert library.title(folder) == "Grand Theft Auto VI"
    assert {library.title(entry) for entry in files.values()} == {None}
    assert all("Grand Theft Auto VI" in library.candidates(entry) for entry in files.values())


def test_a_short_edit_is_at_most_a_possible_excerpt(library: Library):
    files = load(library, "A similarly named export is an edit")
    original, edit = files

    assert library.pairs() == set()
    assert library.pairs(relation="excerpt") == {(original, edit)}
    assert library.title(files[original]) is None


def test_a_background_video_does_not_name_the_game(library: Library):
    case = "A title in a background video"
    files = load(library, case)
    (item,) = observations(case)
    (path,) = files
    clue = read_folders(
        tuple(path.split("/")[:-1]),
        in_year_folder=False,
        is_known_title=lambda _: False,
        main_picture_text=item["primary_frames"],
    )

    assert (clue.title, clue.sure) == ("Orchid Circuit", True)
    assert library.candidates(files[path]) == ["Orchid Circuit"]


def test_an_empty_recording_in_a_mixed_folder_stays_unclassified(library: Library):
    case = "Mixed folder with no reliable title"
    # A titled neighbour in the same folder must not matter.
    neighbour = library.file("Vice/Vice_Session_48.mp4", seconds=600, source="Loose")
    library.refresh()
    correct_game(
        library.db, CorrectionTarget("entry", (neighbour.id,)), GameChoice(new_title="Moon Ink"), actor=OWNER
    )
    files = load(library, case)
    (entry,) = files.values()

    assert library.title(entry) is None
    assert library.candidates(entry) == ["Vice"]
    assert library.assignment(entry).reason


def test_an_owner_correction_holds_for_one_file_only(library: Library):
    files = load(library, "An owner correction overrides a folder")
    (path,) = files
    (item,) = observations("An owner correction overrides a folder")
    correct_game(
        library.db,
        CorrectionTarget("entry", (files[path].id,)),
        GameChoice(new_title=item["confirmed_game"]),
        actor=OWNER,
    )
    sibling = library.file("GTA6/Session_3.mp4", seconds=90, source="Loose")
    library.refresh()

    assert library.title(files[path]) == "Paper Summit"
    assert files[path].relative_path == path
    assert library.title(sibling) is None


@pytest.mark.parametrize("backwards", [False, True])
def test_a_copy_with_two_possible_originals_waits_for_the_owner(library: Library, backwards: bool):
    files = load(library, "Two plausible originals for one derivative", backwards=backwards)
    first, second, copy = "A/Session_12.mp4", "B/Session_12.mp4", "HandBrake/Example Valley/Session 12.mp4"

    assert library.pairs() == {(first, copy), (second, copy)}
    assert {library.title(entry) for entry in files.values()} == {None}

    with pytest.raises(Conflict):
        accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])


def test_a_copy_without_its_original_is_listed_by_itself(library: Library):
    source = library.source("Loose")
    source.health = "degraded"
    files = load(library, "A changed camera clock or missing folder")
    (entry,) = files.values()

    assert entry.presence == "present"
    assert library.pairs() == set()
    assert library.recording(entry).recorded_local is not None


def test_a_link_outlives_an_original_that_goes_offline(library: Library):
    original = library.file("Loose takes/2001-06-08 09-30-10.mp4", seconds=410, source="Other")
    files = load(library, "A changed camera clock or missing folder")
    (copy,) = files.values()
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])

    library.source("Other").health = "offline"
    library.refresh()

    assert library.recording(copy).id == library.recording(original).id
    assert original.presence == "present"


def test_a_renamed_copy_with_a_small_drift_is_one_suggestion(library: Library):
    files = load(library, "Promising rename despite a small duration drift")
    original, copy = files

    assert library.pairs() == {(original, copy)}
    assert library.recording(files[original]).id != library.recording(files[copy]).id
    assert {library.title(entry) for entry in files.values()} == {"Moon Ink"}


def test_matching_samples_keep_the_measured_shift():
    result = judge([Sample(position, True, 100) for position in (300_000, 1_500_000, 2_900_000)])

    assert (result.verdict, result.offset_ms) == ("verified", -100)


# ---------------------------------------------------------------- corrections on two versions


@pytest.fixture
def versions(library: Library) -> tuple[Entry, Entry]:
    original = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    copy = library.file("2024/Moon Ink/Small/take 1.mp4", seconds=60)
    library.refresh()

    return original, copy


def state(library: Library, entry: Entry) -> str:
    return str((library.recording(entry).game_evidence or {})["state"])


def test_two_reviewed_recordings_that_become_one_are_a_conflict_until_settled(
    library: Library, versions: tuple[Entry, Entry]
):
    db = library.db
    original, copy = versions

    for entry, title in ((original, "Orchid Circuit"), (copy, "Paper Summit")):
        choice = GameChoice(new_title=title)
        review_recordings(db, [ReviewItem(library.recording(entry).id, choice)], actor=OWNER)

    saved = accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    recording = library.recording(original)

    assert saved.conflicting_recordings == [recording.id]
    assert (recording.game_id, state(library, original)) == (None, "conflict")
    assert [library.title(entry) for entry in versions] == ["Orchid Circuit", "Paper Summit"]

    # Chosen for the recording as a whole, also when the owner has an old link to the copy.
    choice = GameChoice(game_id=library.game("Paper Summit").id)
    settled = correct_game(db, CorrectionTarget("recording", (recording.id,)), choice, actor=OWNER)
    assert library.recording_title(original) == "Paper Summit"
    assert [library.title(entry) for entry in versions] == ["Paper Summit", "Paper Summit"]

    undo(db, settled.event_id)
    assert state(library, original) == "conflict"


def test_a_correction_on_the_file_of_one_version_is_a_conflict(
    library: Library, versions: tuple[Entry, Entry]
):
    original, copy = versions
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    target = CorrectionTarget("entry", (copy.id,))
    saved = correct_game(library.db, target, GameChoice(new_title="Paper Summit"), actor=OWNER)

    assert saved.conflicting_recordings == [library.recording(original).id]
    assert library.recording_title(original) is None
    assert [library.title(entry) for entry in versions] == ["Moon Ink", "Paper Summit"]


def test_a_correction_on_a_version_that_is_gone_still_counts(library: Library, versions: tuple[Entry, Entry]):
    db = library.db
    original, copy = versions
    choice = GameChoice(new_title="Orchid Circuit")
    review_recordings(db, [ReviewItem(library.recording(original).id, choice)], actor=OWNER)
    accept_pairs(db, [AcceptedPair(item) for item in library.candidate_ids()])
    original.presence = "missing"
    library.refresh()

    assert state(library, copy) == "conflict"


def test_a_decided_pair_is_not_suggested_as_something_else(library: Library):
    original = library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    copy = library.file("2024/Moon Ink/Small/take 1.mp4", seconds=50)
    library.refresh()
    accept_pairs(library.db, [AcceptedPair(item) for item in library.candidate_ids()])
    probe = library.db.get_one(MediaProbe, copy.content_id)
    probe.duration_ms = 60_000
    library.refresh()

    assert library.pairs() == set()
    assert library.pairs("accepted", "excerpt") == {(original.relative_path, copy.relative_path)}


def test_an_open_suggestion_follows_a_corrected_length(library: Library):
    library.file("2024/Moon Ink/take 1.mp4", seconds=60)
    copy = library.file("2024/Moon Ink/Small/take 1.mp4", seconds=50)
    library.refresh()
    before = library.candidate_ids()
    library.db.get_one(MediaProbe, copy.content_id).duration_ms = 60_000
    library.refresh()

    assert library.candidate_ids() == before
    assert len(library.pairs()) == 1
