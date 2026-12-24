"""Folders exactly as stored, filters, order, pages and the state of what cannot be opened."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from runback.core import clock
from runback.core.pagination import encode_cursor
from runback.media.models import MediaProbe
from runback.sources.models import Content

RUN_A = "Recordings/2024/Terraria/Run A"


def test_sources_show_their_years_and_counts(api, share):
    sources = {source["key"]: source for source in api.get("/sources")}
    years = {
        dataset["path"]: dataset["totals"]
        for source in sources.values()
        for dataset in source["datasets"]
        if dataset["path"]
    }
    # The roots themselves are the other two of the 90 folders.
    assert sum(source["totals"]["folders"] for source in sources.values()) == 88
    assert sum(source["totals"]["files"] for source in sources.values()) == 11
    assert sorted(years) == ["2019", "2020", "2021", "2022", "2023", "2024", "2025", "2026"]
    assert years["2026"]["files"] == 0

    top = api.get("/items", source_id=share.sources["Recordings"].id, within="folder")["items"]
    assert [(item["name"], item["folder"]["folders"]) for item in top] == [
        ("2024", 30),
        ("2025", 21),
        ("2026", 0),
    ]


def test_a_folder_lists_exact_names_in_natural_order_with_folders_first(api, share):
    names = api.names(folder_id=share[RUN_A].id, within="folder")
    reversed_names = api.names(folder_id=share[RUN_A].id, within="folder", direction="desc")

    assert names == ["Images", "Mobile", "Session 2.mp4", "Session 10.mp4"]
    assert reversed_names == ["Mobile", "Images", "Session 10.mp4", "Session 2.mp4"]


def test_a_folder_opens_by_its_path_and_knows_its_parents(api, share):
    folder = api.get("/folder", source="Recordings", path="2025/Terraria/Run B/Notes")

    assert folder["item"]["id"] == str(share["Recordings/2025/Terraria/Run B/Notes"].id)
    assert [parent["name"] for parent in folder["parents"]] == ["2025", "Terraria", "Run B"]
    assert (folder["facts"]["pdfs"], folder["facts"]["other_files"]) == (1, 1)

    notes = api.get("/items", folder_id=folder["item"]["id"], within="folder")["items"]
    assert [(item["name"], item["content_state"]) for item in notes] == [
        ("Capture.ridge", "unsupported"),
        ("Field notes.pdf", "ok"),
    ]


@pytest.mark.parametrize("path", ["../secret", "2024/../../secret", "/etc"])
def test_a_path_that_leaves_the_source_is_refused(api, share, path: str):
    assert api.get("/folder", 400, source="Recordings", path=path)["code"] == "unsafe_path"


def test_an_unknown_folder_is_not_found(api, share):
    api.get("/folder", 404, source="Recordings", path="2024/Nothing")
    api.get("/folder", 404, source="Nothing")


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        ({"media_kind": "video"}, 6),
        ({"media_kind": "image"}, 3),
        ({"media_kind": "pdf"}, 1),
        ({"media_kind": "other"}, 1),
        ({"media_kind": ["image", "pdf"]}, 4),
        ({"year": 2024}, 4),
        ({"year": 2025}, 4),
        ({"year": 2020}, 1),
        ({"year": 2023}, 1),
        ({"year_unknown": True}, 1),
        ({"year": 2023, "year_unknown": True}, 2),
        ({"min_duration_ms": 30_000}, 4),
        ({"max_duration_ms": 10_000}, 1),
        ({"media_kind": "video", "min_height": 270, "max_height": 270}, 5),
        ({"media_kind": "video", "max_height": 180}, 1),
        ({"analysis": "analysed"}, 0),
        ({"analysis": "not_analysed"}, 11),
        ({"game_unknown": True}, 1),
    ],
    ids=str,
)
def test_filters_count_files(api, share, filters: dict, expected: int):
    assert api.get("/items", kind="file", with_total=True, **filters)["total"] == expected


def test_filters_by_game_source_and_folder_combine(api, share):
    terraria = share.games["Terraria"].id
    recordings = share.sources["Recordings"].id

    def total(**filters: Any) -> Any:
        return api.get("/items", kind="file", with_total=True, **filters)["total"]

    assert total(source_id=recordings) == 8
    assert total(game_id=terraria) == 8
    assert total(game_id=terraria, media_kind="video") == 4
    assert total(game_id=terraria, media_kind="video", year=2025) == 1
    assert total(folder_id=share[RUN_A].id, media_kind="video") == 3


def test_a_length_that_is_unknown_is_only_listed_when_asked_for(api, share, build):
    build.video(share.sources["Recordings"], "2024/Unknown.mkv", duration_ms=None)

    assert "Unknown.mkv" not in api.names(min_duration_ms=30_000)
    assert "Unknown.mkv" in api.names(min_duration_ms=30_000, duration_unknown=True)
    assert api.names(duration_unknown=True) == ["Unknown.mkv"]


def test_a_date_range_leaves_out_dates_that_are_only_a_year(api, build):
    source = build.source("Clips")
    build.video(source, "a.mp4", recorded=datetime(2024, 3, 10, 23, 59))
    build.video(source, "b.mp4", recorded=datetime(2024, 3, 11))
    build.recording(build.video(source, "c.mp4", recorded=datetime(2024, 1, 1))).recorded_precision = "year"
    build.db.flush()

    assert api.names(recorded_from="2024-01-01", recorded_to="2024-03-10") == ["a.mp4"]


def test_the_name_of_a_folder_is_literal_in_the_place_filter(api, build):
    source = build.source("Clips")
    folder = build.folder(source, "100%_a\\b")
    build.video(source, "100%_a\\b/inside.mp4")
    build.video(source, "100x_a\\b/outside.mp4")

    assert api.names(folder_id=folder.id) == ["inside.mp4"]


SORTS = ["name", "path", "added", "modified", "recorded", "size", "duration"]


@pytest.mark.parametrize("direction", ["asc", "desc"])
@pytest.mark.parametrize("sort", SORTS)
def test_pages_hold_every_item_once_in_every_order(api, share, sort: str, direction: str):
    query = {"sort": sort, "direction": direction, "limit": 7}
    whole = [item["id"] for item in api.get("/items", **{**query, "limit": 200})["items"]]
    paged: list[str] = []
    cursor = None

    while True:
        page = api.get("/items", **query, **({"cursor": cursor} if cursor else {}))
        paged += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]

        if cursor is None:
            break

    assert len(whole) == 99
    assert paged == whole


def test_the_pages_of_one_folder_keep_folders_first(api, share):
    folder = share[RUN_A].id
    first = api.get("/items", folder_id=folder, within="folder", direction="desc", limit=3)
    second = api.get(
        "/items", folder_id=folder, within="folder", direction="desc", limit=3, cursor=first["next_cursor"]
    )

    assert [item["name"] for item in first["items"] + second["items"]] == [
        "Mobile",
        "Images",
        "Session 10.mp4",
        "Session 2.mp4",
    ]


def test_a_new_file_does_not_disturb_the_next_page(api, share, build):
    first = api.get("/items", kind="file", limit=3)
    build.video(share.sources["Recordings"], "2024/A new one.mp4")
    second = api.get("/items", kind="file", limit=200, cursor=first["next_cursor"])
    names = [item["name"] for item in first["items"] + second["items"]]

    assert "A new one.mp4" not in names
    assert len(names) == 11


@pytest.mark.parametrize("cursor", ["", "x", "bm90IGpzb24", "WyJhIl0"])
def test_a_cursor_that_is_not_ours_is_refused(api, share, cursor: str):
    assert api.get("/items", 400, cursor=cursor)["code"] == "invalid_cursor"


@pytest.mark.parametrize(
    ("path", "values"),
    [
        ("/continue-watching", ["continue", "2024-01-01T00:00:00", str(UUID(int=1))]),
        ("/recent", ["recent", "2024-01-01T00:00:00", str(UUID(int=1))]),
        ("/bookmarks", ["bookmarks", "2024-01-01T00:00:00", str(UUID(int=1))]),
        ("/search/notes", ["notes", "2024-01-01T00:00:00", str(UUID(int=1))]),
        ("/search/games", ["games", True, "terraria", str(UUID(int=1))]),
    ],
)
def test_a_cursor_with_values_of_another_type_is_refused(api, share, path: str, values: list):
    query = {"q": "terraria"} if path.startswith("/search") else {}

    assert api.get(path, 400, cursor=encode_cursor(values), **query)["code"] == "invalid_cursor"


def test_a_cursor_only_fits_its_own_order(api, share):
    cursor = api.get("/items", limit=1)["next_cursor"]

    assert api.get("/items", 400, sort="size", cursor=cursor)["code"] == "invalid_cursor"


# ---------------------------------------------------------------- availability


def test_an_offline_year_keeps_its_files_and_leaves_others_alone(api, share, build):
    build.dataset(share.sources["Recordings"], "2024").health = "offline"
    build.db.flush()
    items = {item["path"]: item for item in api.get("/items", kind="file", limit=200)["items"]}
    folders = api.get("/items", source_id=share.sources["Recordings"].id, within="folder")["items"]

    assert len(items) == 11
    assert items["2024/Terraria/Run A/Session 2.mp4"]["availability"] == "offline"
    assert items["2025/Terraria/Run B/Session 2.mp4"]["availability"] == "available"
    assert [folder["folder"]["state"] for folder in folders] == ["unreachable", "has_items", "empty"]
    assert api.get("/items", availability="offline", kind="file", with_total=True)["total"] == 4


def test_a_year_that_must_be_checked_is_not_called_empty(api, share, build):
    build.dataset(share.sources["Recordings"], "2026").health = "unverified"
    build.db.flush()

    assert api.get("/folder", source="Recordings", path="2026")["facts"]["state"] == "not_checked"


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"access": "denied"}, "no_access"),
        ({"access": "excluded"}, "excluded"),
        ({"access": "unreadable"}, "unreadable"),
        ({"stability": "growing"}, "growing"),
    ],
    ids=str,
)
def test_each_problem_has_its_own_state(api, share, build, change: dict, expected: str):
    entry = share[f"{RUN_A}/Session 2.mp4"]

    for name, value in change.items():
        setattr(entry, name, value)

    build.db.flush()

    assert api.get(f"/items/{entry.id}")["item"]["availability"] == expected


def test_a_missing_file_is_listed_only_when_asked_for(api, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    entry.presence = "missing"
    build.db.flush()

    assert len(api.names(kind="file")) == 10
    assert api.names(availability="missing") == ["Session 2.mp4"]
    assert api.get(f"/items/{entry.id}")["item"]["availability"] == "missing"
    assert api.get("/folder", source="Recordings", path="2024/Terraria/Run A")["facts"]["missing_files"] == 1


# ---------------------------------------------------------------- hidden files


def test_a_hidden_file_is_only_in_its_own_folder(api, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    entry.hidden_at = clock.now()
    build.db.flush()
    in_folder = api.get("/items", folder_id=share[RUN_A].id, within="folder")["items"]

    assert [(item["name"], item["hidden"]) for item in in_folder if item["kind"] == "file"] == [
        ("Session 2.mp4", True),
        ("Session 10.mp4", False),
    ]
    assert len(api.names(kind="file")) == 10
    assert api.names(hidden_only=True) == ["Session 2.mp4"]
    assert api.get(f"/items/{entry.id}")["item"]["hidden"] is True

    facts = api.get("/folder", source="Recordings", path="2024/Terraria/Run A")["facts"]
    assert (facts["files"], facts["hidden_files"]) == (2, 1)


def test_removing_a_source_hides_all_its_files(api, share, build):
    share.sources["Recordings-Archive"].removed_at = clock.now()
    build.db.flush()

    assert len(api.names(kind="file")) == 8
    # A source that is no longer used is not "Hidden by you" (rule 177).
    assert api.names(kind="file", hidden_only=True) == []
    assert [source["key"] for source in api.get("/sources")] == ["Recordings"]


# ---------------------------------------------------------------- one item, recent items, list state


def test_an_item_tells_where_the_same_bytes_are_too(api, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    copy = build.file(
        share.sources["Recordings"], "2024/Copy.mp4", content=build.db.get_one(Content, entry.content_id)
    )
    detail = api.get(f"/items/{entry.id}")

    assert [item["id"] for item in detail["same_file_elsewhere"]] == [str(copy.id)]


def test_a_pdf_remembers_its_last_page_until_its_bytes_change(api, share, build):
    entry = share["Recordings/2025/Terraria/Run B/Notes/Field notes.pdf"]
    api("POST", f"/items/{entry.id}/opened", json={"page_number": 2})
    api("POST", f"/items/{entry.id}/opened", json={})

    assert api.get(f"/items/{entry.id}")["last_page"] == 2
    assert [row["item"]["name"] for row in api.get("/recent")["items"]] == ["Field notes.pdf"]
    assert api.get("/continue-watching")["items"] == []

    build.replace(entry, build.content("pdf"))

    assert api.get(f"/items/{entry.id}")["last_page"] is None


def test_only_a_pdf_has_a_last_page(api, share):
    video = share[f"{RUN_A}/Session 2.mp4"]

    api("POST", f"/items/{video.id}/opened", 400, json={"page_number": 2})


def test_recent_items_come_newest_first_and_without_hidden_ones(api, share, build):
    paths = [f"{RUN_A}/Session 2.mp4", f"{RUN_A}/Session 10.mp4", f"{RUN_A}/Images/Lookout.png"]

    for path in paths:
        api("POST", f"/items/{share[path].id}/opened", json={})

    share[paths[1]].hidden_at = clock.now()
    build.db.flush()
    first = api.get("/recent", limit=1)
    second = api.get("/recent", limit=1, cursor=first["next_cursor"])

    assert [page["items"][0]["item"]["name"] for page in (first, second)] == ["Lookout.png", "Session 2.mp4"]
    assert second["next_cursor"] is None


def test_the_state_of_a_list_is_kept(api, share):
    key = f"folder:{share[RUN_A].id}"
    state = {
        "view": "grid",
        "sort": "added",
        "direction": "desc",
        "anchor_id": str(share[RUN_A].id),
        "offset_px": 4,
    }
    api("PUT", f"/browse-state/{key}", json=state)
    api("PUT", f"/browse-state/{key}", json={**state, "view": "list"})

    assert api.get(f"/browse-state/{key}") == {**state, "view": "list"}
    assert api.get("/browse-state/sources")["view"] is None
    api("PUT", "/browse-state/search:zebrafish", 422, json=state)


def test_the_date_added_is_when_the_app_first_saw_a_file(api, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    entry.first_seen_at = datetime.now(UTC) + timedelta(hours=1)
    entry.modified_at = datetime(2001, 1, 1, tzinfo=UTC)
    build.db.flush()

    assert api.names(kind="file", sort="added", direction="desc", limit=1) == ["Session 2.mp4"]


def test_a_failed_check_shows_on_the_item(api, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    build.db.get_one(MediaProbe, entry.content_id).state = "failed"
    build.db.flush()

    assert api.get(f"/items/{entry.id}")["item"]["content_state"] == "failed"
