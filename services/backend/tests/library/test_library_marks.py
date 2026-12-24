"""Bookmarks and notes: what they stay with, repeating, removing, undoing and carrying over."""

from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, func, select

from runback.activity.models import ActivityEvent
from runback.core import clock
from runback.core.db import session_scope
from runback.documents.models import DocumentInfo
from runback.library.bookmarks import BookmarkInput, add_bookmark, restore_bookmark
from runback.library.models import Bookmark, Note
from runback.moments.models import Moment
from runback.sources.models import Content
from tests.library.builder import LibraryBuilder

RUN_A = "Recordings/2024/Terraria/Run A"
SESSION_2 = f"{RUN_A}/Session 2.mp4"
SESSION_10 = f"{RUN_A}/Session 10.mp4"
MOBILE = f"{RUN_A}/Mobile/Session 10.mp4"
PICTURE = "Recordings/2025/Terraria/Run B/Images/Lookout.png"
PDF = "Recordings/2025/Terraria/Run B/Notes/Field notes.pdf"


@pytest.fixture
def mark(api):
    """Bookmarks a second of a video, or a file, or a page of it."""

    def mark(entry, position_ms: int | None = None, status: int = 200, **more):
        target: dict[str, str | int]

        if position_ms is None:
            target = {"entry_id": str(entry.id)}
        else:
            target = {"content_id": str(entry.content_id), "position_ms": position_ms}

        return api("POST", "/bookmarks", status, json={**target, **more})

    return mark


@pytest.fixture
def listed(api):
    return lambda **filters: api.get("/bookmarks", **filters)["items"]


def count(db, model) -> Any:
    return db.scalar(select(func.count()).select_from(model).where(model.deleted_at.is_(None)))


# ---------------------------------------------------------------- bookmarks


def test_a_second_a_picture_and_a_page_are_three_kinds(share, mark, listed):
    mark(share[SESSION_10], 9_000, title="Red enemy", note="Run!")
    mark(share[PICTURE], title="Tower")
    mark(share[PDF], page_number=2, note="Lantern")

    assert [(row["target"], row["position_ms"], row["page_number"], row["title"]) for row in listed()] == [
        ("page", None, 2, None),
        ("file", None, None, "Tower"),
        ("moment", 9_000, None, "Red enemy"),
    ]
    assert [row["recording_id"] is None for row in listed()] == [True, True, False]
    assert [row["item"]["name"] for row in listed(target="page")] == ["Field notes.pdf"]


def test_a_quick_mark_gets_its_name_later(api, share, mark, listed):
    bookmark = mark(share[SESSION_2], 9_000)["bookmark"]
    api("PATCH", f"/bookmarks/{bookmark['id']}", json={"title": "Bridge"})
    api("PATCH", f"/bookmarks/{bookmark['id']}", json={"note": "Later"})
    assert [(row["title"], row["note"]) for row in listed()] == [("Bridge", "Later")]

    api("PATCH", f"/bookmarks/{bookmark['id']}", json={"title": "  "})
    assert [(row["title"], row["note"]) for row in listed()] == [(None, "Later")]


def test_repeating_a_bookmark_changes_nothing(db, share, mark):
    for target in ((share[SESSION_2], 9_000), (share[PICTURE],)):
        first, second = mark(*target, title="A"), mark(*target, title="A")
        assert second["bookmark"]["id"] == first["bookmark"]["id"]
        assert second["event_id"] is None

    assert (count(db, Bookmark), count(db, Moment)) == (2, 1)
    # The place is taken, and what the owner wrote there is not replaced.
    assert mark(share[PICTURE], status=409, title="B")["code"] == "already_bookmarked"


def test_two_requests_at_once_make_one_bookmark(committed_database: Engine):
    with session_scope() as db:
        build = LibraryBuilder(db)
        content_id = build.video(build.source("Clips"), "a.mp4").content_id

    given = BookmarkInput(content_id=content_id, position_ms=9_000)

    def add(_: int) -> UUID:
        with session_scope() as db:
            return add_bookmark(db, given).bookmark.id

    with ThreadPoolExecutor(4) as pool:
        ids = set(pool.map(add, range(4)))

    with session_scope() as db:
        assert (len(ids), count(db, Bookmark), count(db, Moment)) == (1, 1, 1)


@pytest.mark.parametrize(
    ("path", "target", "code"),
    [
        (SESSION_2, {"position_ms": 32_001}, "position_out_of_range"),
        (PDF, {"page_number": 3}, "page_out_of_range"),
        (PICTURE, {"page_number": 1}, "no_pages"),
    ],
)
def test_a_place_that_does_not_exist_is_refused(share, mark, path: str, target: dict, code: str):
    assert mark(share[path], status=400, **target)["code"] == code


@pytest.mark.parametrize("given", [{}, {"position_ms": 1}, {"page_number": 1}, {"title": "a"}])
def test_a_bookmark_needs_one_target(api, db, given: dict):
    api("POST", "/bookmarks", 422, json=given)


def test_a_folder_cannot_be_bookmarked(share, mark):
    mark(share[RUN_A], status=404)


def test_one_second_in_two_copies_is_one_bookmark(api, db, share, build, mark, listed):
    original, mobile = share[SESSION_10], share[MOBILE]
    bookmark = mark(original, 9_000, title="Red enemy")["bookmark"]
    old = build.pair(original, mobile, offset_ms=2_000)

    # 9 s of the original is 7 s of a copy that starts 2 s later.
    assert mark(mobile, 7_000)["bookmark"]["id"] == bookmark["id"]
    assert (count(db, Bookmark), count(db, Moment)) == (1, 1)

    recording = build.recording(original).id
    [shown] = listed(recording_id=recording, content_id=mobile.content_id)
    assert (shown["position_ms"], shown["shown_position_ms"]) == (9_000, 7_000)
    assert api.get("/search/bookmarks", q="red enemy")["total"] == 1

    build.unpair(mobile, old)
    assert [row["id"] for row in listed(recording_id=recording)] == [bookmark["id"]]
    assert listed(recording_id=old.id) == []


def test_an_unchecked_copy_does_not_show_a_position(share, build, mark, listed):
    mark(share[SESSION_10], 9_000)
    build.pair(share[SESSION_10], share[MOBILE], alignment="unverified")
    [shown] = listed(recording_id=build.recording(share[MOBILE]).id, content_id=share[MOBILE].content_id)

    assert (shown["position_ms"], shown["shown_position_ms"]) == (9_000, None)


def test_a_copy_does_not_show_a_second_beyond_its_end(share, build, mark, listed):
    original = share[SESSION_10]
    mark(original, 10_000)
    mark(original, 25_000)
    # An excerpt of 8 seconds that starts at 5 s.
    excerpt = build.video(share.sources["Recordings"], "2024/Excerpt.mp4", duration_ms=8_000)
    build.pair(original, excerpt, offset_ms=5_000)
    rows = listed(recording_id=build.recording(original).id, content_id=excerpt.content_id)

    assert [(row["position_ms"], row["shown_position_ms"]) for row in rows] == [
        (25_000, None),
        (10_000, 5_000),
    ]


def test_removing_a_bookmark_tells_what_goes_and_can_be_undone(api, db, share, mark, listed):
    bookmark = mark(share[SESSION_2], 9_000, title="Bridge", note="Built here")["bookmark"]
    mark(share[SESSION_10], 9_000)
    removal = api("DELETE", f"/bookmarks/{bookmark['id']}")

    assert removal["text_removed"] is True
    assert (len(listed()), count(db, Moment)) == (1, 1)
    api("DELETE", f"/bookmarks/{bookmark['id']}", 404)

    api("POST", f"/undo/{removal['event_id']}")
    assert {(row["title"], row["note"]) for row in listed()} == {("Bridge", "Built here"), (None, None)}


def test_a_suggested_moment_outlives_its_bookmark(api, db, share, build, mark):
    entry = share[SESSION_2]
    moment = Moment(
        recording_id=build.recording(entry).id,
        content_id=entry.content_id,
        start_ms=9_000,
        title="Boss",
        origin="suggested",
    )
    db.add(moment)
    db.flush()
    bookmark = Bookmark(moment_id=moment.id)
    db.add(bookmark)
    db.flush()

    assert api("DELETE", f"/bookmarks/{bookmark.id}")["text_removed"] is False
    assert moment.deleted_at is None


def test_bookmarks_follow_a_rename_and_a_move(share, build, mark, listed):
    pdf, picture = share[PDF], share[PICTURE]
    mark(pdf, page_number=2)
    mark(picture)
    build.move(pdf, share.sources["Recordings"], "2025/Terraria/Run B/Notes.pdf")
    build.move(picture, share.sources["Recordings"], "2025/Tower.png")

    assert [(row["item"]["path"], row["page_number"]) for row in listed()] == [
        ("2025/Tower.png", None),
        ("2025/Terraria/Run B/Notes.pdf", 2),
    ]
    assert not any(row["earlier_version"] for row in listed())


@pytest.mark.parametrize(("path", "page"), [(PICTURE, {}), (PDF, {"page_number": 2})])
def test_a_version_that_comes_back_can_be_marked_again(api, share, build, mark, path: str, page: dict):
    """A, then B with the marks carried over, then A again with new marks, and those carried over as well."""
    entry = share[path]
    first = build.db.get_one(Content, entry.content_id)
    second = build.content(first.media_kind)

    if path == PDF:
        build.describe_pdf(second.id, ["One", "Two"])

    def leave_behind(bookmark: dict) -> None:
        build.db.get_one(Bookmark, UUID(bookmark["id"])).left_behind_at = clock.now()
        build.db.flush()

    seen = set()

    for content in (second, first, second):
        marked = mark(entry, **page)["bookmark"]
        seen.add(marked["id"])
        assert mark(entry, **page)["bookmark"]["id"] == marked["id"]
        leave_behind(marked)
        build.replace(entry, content)

    # Removed and brought back, next to the one that was left behind in the same version.
    last = mark(entry, **page)["bookmark"]
    api("DELETE", f"/bookmarks/{last['id']}")
    restore_bookmark(build.db, UUID(last["id"]))

    assert len({*seen, last["id"]}) == 4


def test_a_bookmark_on_a_hidden_or_missing_file_stays_listed(share, build, mark, listed):
    mark(share[SESSION_2], 9_000)
    mark(share[PICTURE])
    share[SESSION_2].hidden_at = clock.now()
    picture = share[PICTURE]
    picture.presence = "missing"
    build.db.flush()

    assert [(row["item"]["hidden"], row["item"]["availability"]) for row in listed()] == [
        (False, "missing"),
        (True, "available"),
    ]


def test_many_files_are_bookmarked_together(api, db, share, listed):
    entries = [share[SESSION_2], share[PICTURE], share[PDF]]
    given = {"entry_ids": [str(entry.id) for entry in entries]}
    first = api("POST", "/bookmarks/files", json=given)
    second = api("POST", "/bookmarks/files", json=given)

    assert (first["added"], first["already_bookmarked"]) == (3, 0)
    assert (second["added"], second["already_bookmarked"], second["event_id"]) == (0, 3, None)

    children = select(func.count()).where(ActivityEvent.parent_event_id == UUID(first["event_id"]))
    assert db.scalar(children) == 3

    undone = api("POST", f"/undo/{first['event_id']}")
    assert listed() == []
    api("POST", f"/undo/{undone['event_id']}")
    assert len(listed()) == 3


def test_a_bulk_bookmark_is_refused_as_a_whole(api, db, share):
    unknown = "00000000-0000-7000-8000-000000000000"
    api("POST", "/bookmarks/files", 404, json={"entry_ids": [str(share[PICTURE].id), unknown]})
    api("POST", "/bookmarks/files", 422, json={"entry_ids": [str(share[PICTURE].id)] * 501})

    assert count(db, Bookmark) == 0


def test_bookmarks_are_paged_newest_first(api, share, mark):
    ids = [mark(share[SESSION_2], second * 1000)["bookmark"]["id"] for second in range(5)]
    first = api.get("/bookmarks", limit=3)
    second = api.get("/bookmarks", limit=3, cursor=first["next_cursor"])

    assert [row["id"] for row in first["items"] + second["items"]] == ids[::-1]
    assert (first["total"], second["next_cursor"]) == (5, None)


# ---------------------------------------------------------------- notes


def test_notes_belong_to_a_recording_a_file_or_a_folder(api, share, build):
    recording = str(build.recording(share[SESSION_2]).id)
    folder = str(share[RUN_A].id)
    api("POST", "/notes", json={"recording_id": recording, "body": "First night"})
    api("POST", "/notes", json={"entry_id": folder, "body": "The long run"})

    [on_recording] = api.get("/notes", recording_id=recording)
    [on_folder] = api.get("/notes", entry_id=folder)
    assert (on_recording["body"], on_recording["item"]["name"]) == ("First night", "Session 2.mp4")
    assert (on_folder["body"], on_folder["item"]["name"]) == ("The long run", "Run A")
    api.get("/notes", 400)


def test_a_note_stays_with_its_own_video_when_a_pair_is_undone(api, share, build):
    original, mobile = share[SESSION_10], share[MOBILE]
    old = build.pair(original, mobile)
    recording = build.recording(original).id
    note = {"recording_id": str(recording), "content_id": str(mobile.content_id), "body": "On the phone"}
    api("POST", "/notes", json=note)
    assert len(api.get("/notes", recording_id=recording)) == 1

    build.unpair(mobile, old)
    assert api.get("/notes", recording_id=recording) == []
    assert len(api.get("/notes", recording_id=old.id)) == 1


def test_text_that_the_database_cannot_hold_is_cleaned(api, share):
    entry = str(share[PICTURE].id)

    assert api("POST", "/notes", json={"entry_id": entry, "body": "a\0b"})["note"]["body"] == "ab"
    api("POST", "/notes", 422, json={"entry_id": entry, "body": "   "})
    api("POST", "/notes", 422, json={"entry_id": entry, "body": "a" * 10_001})


# ---------------------------------------------------------------- undo


def test_changes_are_undone_and_done_again(api, share):
    entry = str(share[PICTURE].id)
    added = api("POST", "/notes", json={"entry_id": entry, "body": "one"})
    note = added["note"]["id"]
    changed = api("PATCH", f"/notes/{note}", json={"body": "two"})

    def body() -> Any:
        return api.get("/notes", entry_id=entry)[0]["body"]

    undone = api("POST", f"/undo/{changed['event_id']}")
    assert body() == "one"
    assert api("POST", f"/undo/{changed['event_id']}", 409)["code"] == "already_undone"

    api("POST", f"/undo/{undone['event_id']}")
    assert body() == "two"

    removed = api("DELETE", f"/notes/{note}")
    api("POST", f"/undo/{removed['event_id']}")
    assert body() == "two"


def test_undo_is_refused_when_the_same_field_changed_since(api, share, mark):
    bookmark = mark(share[PICTURE], title="One")["bookmark"]["id"]
    renamed = api("PATCH", f"/bookmarks/{bookmark}", json={"title": "Two"})
    api("PATCH", f"/bookmarks/{bookmark}", json={"note": "Another field"})
    undone = api("POST", f"/undo/{renamed['event_id']}")
    api("PATCH", f"/bookmarks/{bookmark}", json={"title": "Three"})

    assert api("POST", f"/undo/{undone['event_id']}", 409)["code"] == "changed_since"


def test_a_value_that_is_back_again_does_not_allow_the_older_undo(api, share):
    entry = str(share[PICTURE].id)
    note = api("POST", "/notes", json={"entry_id": entry, "body": "A"})["note"]["id"]
    first = api("PATCH", f"/notes/{note}", json={"body": "B"})
    api("PATCH", f"/notes/{note}", json={"body": "A"})
    latest = api("PATCH", f"/notes/{note}", json={"body": "B"})

    assert api("POST", f"/undo/{first['event_id']}", 409)["code"] == "changed_since"

    api("POST", f"/undo/{latest['event_id']}")
    assert api.get("/notes", entry_id=entry)[0]["body"] == "A"


def test_undo_never_writes_text_that_history_altered(api, share):
    entry = str(share[PICTURE].id)
    note = api("POST", "/notes", json={"entry_id": entry, "body": "Gate password: swordfish"})["note"]["id"]
    changed = api("PATCH", f"/notes/{note}", json={"body": "two"})

    assert api("POST", f"/undo/{changed['event_id']}", 409)["code"] == "not_kept"
    assert api.get("/notes", entry_id=entry)[0]["body"] == "two"


def test_the_history_page_shows_a_change_and_that_it_was_undone(api, signed_in_client, share, mark):
    bookmark = mark(share[PICTURE], title="One")["bookmark"]["id"]
    renamed = api("PATCH", f"/bookmarks/{bookmark}", json={"title": "Two"})["event_id"]
    undone = api("POST", f"/undo/{renamed}")["event_id"]
    shown = signed_in_client.get(f"/api/activity/{renamed}").json()

    assert shown["changes"] == {"title": {"before": "One", "after": "Two"}}
    assert shown["corrected_by_ids"] == [undone]
    assert shown["undo"]["reason"] == "already_undone"


def test_an_undo_event_points_at_what_it_corrects(api, db, share, mark):
    added = mark(share[PICTURE])
    undone = api("POST", f"/undo/{added['event_id']}")
    event = db.get_one(ActivityEvent, UUID(undone["event_id"]))

    assert (str(event.corrects_event_id), event.action) == (added["event_id"], "bookmark.removed")


def test_saved_searches_are_undone_by_name_only(api, db):
    saved = api("POST", "/saved-searches", json={"name": "Old", "search": {"q": "x"}})
    path = f"/saved-searches/{saved['saved_search']['id']}"
    renamed = api("PATCH", path, json={"name": "New"})
    api("POST", f"/undo/{renamed['event_id']}")
    assert api.get(path)["name"] == "Old"

    redefined = api("PATCH", path, json={"search": {"q": "y"}})
    api("POST", f"/undo/{redefined['event_id']}", 409)

    removed = api("DELETE", path)
    api("POST", f"/undo/{removed['event_id']}")
    assert api.get(path)["search"]["q"] == "y"


def test_undoing_a_return_is_refused_after_a_later_edit(api, share, mark):
    entry = str(share[PICTURE].id)
    note = api("POST", "/notes", json={"entry_id": entry, "body": "one"})["note"]["id"]
    bookmark = mark(share[PICTURE], title="One")["bookmark"]["id"]
    search = api("POST", "/saved-searches", json={"name": "One", "search": {"q": "x"}})["saved_search"]["id"]

    for path, edited in (
        (f"/notes/{note}", {"body": "two"}),
        (f"/bookmarks/{bookmark}", {"title": "Two"}),
        (f"/saved-searches/{search}", {"search": {"q": "y"}}),
    ):
        restored = api("POST", f"/undo/{api('DELETE', path)['event_id']}")
        removed_again = api("POST", f"/undo/{restored['event_id']}")
        restored = api("POST", f"/undo/{removed_again['event_id']}")
        api("PATCH", path, json=edited)

        assert api("POST", f"/undo/{restored['event_id']}", 409)["code"] == "changed_since"


def test_undoing_a_saved_search_is_refused_after_it_was_edited(api):
    saved = api("POST", "/saved-searches", json={"name": "Fish", "search": {"q": "x"}})
    path = f"/saved-searches/{saved['saved_search']['id']}"
    api("PATCH", path, json={"search": {"q": "y"}})

    assert api("POST", f"/undo/{saved['event_id']}", 409)["code"] == "changed_since"
    assert api.get(path)["search"]["q"] == "y"


def test_other_events_have_nothing_to_undo_here(api, db):
    api("POST", "/undo/00000000-0000-7000-8000-000000000000", 404)


# ---------------------------------------------------------------- replaced files


@pytest.fixture
def replaced_video(api, share, build, mark):
    """`Session 2.mp4` with owner data, replaced by a video of 20 seconds."""
    entry = share[SESSION_2]
    old_id = entry.content_id
    mark(entry, 9_000, title="Bridge")
    mark(entry, 25_000, title="Late")
    api("POST", "/notes", json={"recording_id": str(build.recording(entry).id), "body": "Keep"})
    api("PUT", f"/positions/{old_id}", json={"position_ms": 15_000})

    content = build.content("video")
    build.replace(entry, content)
    build.describe_video(content.id, duration_ms=20_000)

    return entry, old_id


def test_owner_data_stays_with_the_replaced_version(api, build, listed, replaced_video):
    entry, old_id = replaced_video
    [earlier] = api.get(f"/items/{entry.id}")["earlier_versions"]

    assert earlier == {
        "content_id": str(old_id),
        "replaced_at": earlier["replaced_at"],
        "bookmarks": 2,
        "notes": 1,
        "has_position": True,
        "in_another_place": False,
    }
    assert api.get(f"/positions/{entry.content_id}") is None
    assert listed(recording_id=build.recording(entry).id) == []
    assert [row["earlier_version"] for row in listed()] == [True, True]


def test_carrying_over_moves_what_fits_once(api, build, listed, replaced_video):
    entry, old_id = replaced_video
    given = {"from_content_id": str(old_id)}
    result = api("POST", f"/items/{entry.id}/carry-over", json=given)

    assert (result["bookmarks"], result["notes"], result["position"]) == (1, 1, True)
    assert [(row["title"], row["position_ms"], row["reason"]) for row in result["left_behind"]] == [
        ("Late", 25_000, "beyond_the_end")
    ]
    recording = build.recording(entry).id
    assert [row["title"] for row in listed(recording_id=recording)] == ["Bridge"]
    assert [row["body"] for row in api.get("/notes", recording_id=recording)] == ["Keep"]
    assert api.get(f"/positions/{entry.content_id}")["position_ms"] == 15_000

    again = api("POST", f"/items/{entry.id}/carry-over", json=given)
    assert (again["bookmarks"], again["event_id"]) == (0, None)

    api("POST", f"/undo/{result['event_id']}")
    assert listed(recording_id=recording) == []
    [earlier] = api.get(f"/items/{entry.id}")["earlier_versions"]
    assert (earlier["bookmarks"], earlier["notes"], earlier["has_position"]) == (2, 1, True)


@pytest.fixture
def carry_over(api):
    def carry_over(entry, old_id, status: int = 200):
        return api("POST", f"/items/{entry.id}/carry-over", status, json={"from_content_id": str(old_id)})

    return carry_over


@pytest.fixture
def watched_and_replaced(api, share, build):
    """`Session 2.mp4` with only a position, replaced by a video that was not read yet."""
    entry = share[SESSION_2]
    old_id = entry.content_id
    api("PUT", f"/positions/{old_id}", json={"position_ms": 15_000})
    content = build.content("video")
    build.replace(entry, content)

    return entry, old_id, content


def test_a_position_waits_until_the_new_version_is_read(api, build, carry_over, watched_and_replaced):
    entry, old_id, content = watched_and_replaced
    assert carry_over(entry, old_id, 409)["code"] == "version_not_ready"

    build.describe_video(content.id, duration_ms=10_000)
    result = carry_over(entry, old_id)

    assert [(row["kind"], row["reason"]) for row in result["left_behind"]] == [("position", "beyond_the_end")]
    assert (result["position"], result["event_id"]) == (False, None)
    assert api.get(f"/positions/{old_id}")["position_ms"] == 15_000


def test_a_carried_over_position_goes_back_and_forth(api, build, carry_over, watched_and_replaced):
    entry, old_id, content = watched_and_replaced
    build.describe_video(content.id, duration_ms=20_000)
    watched_at = api.get(f"/positions/{old_id}")["updated_at"]
    result = carry_over(entry, old_id)

    undone = api("POST", f"/undo/{result['event_id']}")
    assert undone["position_left"] is False
    assert api.get(f"/positions/{content.id}") is None
    back = api.get(f"/positions/{old_id}")
    assert (back["position_ms"], back["updated_at"]) == (15_000, watched_at)

    again = api("POST", f"/undo/{undone['event_id']}")
    assert api.get(f"/positions/{old_id}") is None
    assert api.get(f"/positions/{content.id}")["position_ms"] == 15_000

    # Watched since, and there is nothing else to undo.
    api("PUT", f"/positions/{content.id}", json={"position_ms": 16_000})
    assert api("POST", f"/undo/{again['event_id']}", 409)["code"] == "changed_since"
    assert api.get(f"/positions/{content.id}")["position_ms"] == 16_000


def test_undoing_a_carry_over_says_that_a_newer_position_stayed(api, carry_over, replaced_video):
    entry, old_id = replaced_video
    result = carry_over(entry, old_id)
    api("PUT", f"/positions/{entry.content_id}", json={"position_ms": 16_000})
    undone = api("POST", f"/undo/{result['event_id']}")

    assert undone["position_left"] is True
    assert api.get(f"/positions/{entry.content_id}")["position_ms"] == 16_000
    [earlier] = api.get(f"/items/{entry.id}")["earlier_versions"]
    assert (earlier["bookmarks"], earlier["has_position"]) == (2, False)

    # Doing it again moves the marks only.
    api("POST", f"/undo/{undone['event_id']}")
    [earlier] = api.get(f"/items/{entry.id}")["earlier_versions"]
    assert (earlier["bookmarks"], earlier["notes"]) == (1, 0)


def test_notes_on_a_recording_stay_reachable(api, share, build, carry_over):
    entry = share[SESSION_2]
    old_id, recording = entry.content_id, build.recording(entry).id
    api("POST", "/notes", json={"recording_id": str(recording), "body": "Keep"})
    video = build.content("video")
    build.replace(entry, video)
    assert carry_over(entry, old_id, 409)["code"] == "version_not_ready"

    build.replace(entry, build.content("other"))
    refused = carry_over(entry, old_id)
    assert [(row["kind"], row["reason"]) for row in refused["left_behind"]] == [("note", "not_a_video")]
    assert (refused["notes"], refused["event_id"]) == (0, None)

    build.replace(entry, video)
    new_recording = build.describe_video(video.id).id
    moved = carry_over(entry, old_id)
    assert [row["body"] for row in api.get("/notes", recording_id=new_recording)] == ["Keep"]

    api("POST", f"/undo/{moved['event_id']}")
    assert [row["body"] for row in api.get("/notes", recording_id=recording)] == ["Keep"]
    assert build.db.scalars(select(Note.recording_id)).one() == recording


@pytest.mark.parametrize("path", [SESSION_2, PDF])
def test_undoing_a_carry_over_does_not_double_a_newer_bookmark(
    api, share, build, mark, listed, carry_over, path: str
):
    entry = share[path]
    old = build.db.get_one(Content, entry.content_id)
    place = {"page_number": 2} if path == PDF else {"position_ms": 9_000}
    mark(entry, **place, title="First")
    new = build.content(old.media_kind)
    build.replace(entry, new)

    if path == PDF:
        build.describe_pdf(new.id, ["One", "Two"])
    else:
        build.describe_video(new.id)

    moved = carry_over(entry, old.id)
    build.replace(entry, old)
    mark(entry, **place, title="Second")

    assert api("POST", f"/undo/{moved['event_id']}", 409)["code"] == "already_bookmarked"
    assert [(row["title"], row["content_id"]) for row in listed()] == [
        ("Second", str(old.id)),
        ("First", str(new.id)),
    ]


def test_a_version_that_is_elsewhere_keeps_its_data(api, share, build, replaced_video):
    entry, old_id = replaced_video
    build.file(share.sources["Recordings"], "2024/Old.mp4", content=build.db.get_one(Content, old_id))
    result = api("POST", f"/items/{entry.id}/carry-over", 409, json={"from_content_id": str(old_id)})

    assert result["code"] == "version_still_present"


def test_carrying_over_waits_until_the_new_version_is_read(api, share, build, mark):
    entry = share[SESSION_2]
    old_id = entry.content_id
    mark(entry, 9_000)
    build.replace(entry, build.content("video"))
    result = api("POST", f"/items/{entry.id}/carry-over", 409, json={"from_content_id": str(old_id)})

    assert result["code"] == "version_not_ready"


def test_a_page_that_is_gone_needs_another_page(api, share, build, mark, listed):
    entry = share[PDF]
    old_id = entry.content_id
    bookmark = mark(entry, page_number=2, title="Lantern", note="Here")["bookmark"]["id"]
    content = build.content("pdf")
    build.replace(entry, content)
    build.describe_pdf(content.id, ["Field notes."])

    [shown] = listed()
    assert (shown["earlier_version"], shown["page_number"]) == (True, 2)
    assert api.get("/search/text", q="copper lantern")["total"] == 0

    given = {"from_content_id": str(old_id)}
    refused = api("POST", f"/items/{entry.id}/carry-over", json=given)
    assert [(row["page_number"], row["reason"]) for row in refused["left_behind"]] == [(2, "page_missing")]

    moved = api("POST", f"/items/{entry.id}/carry-over", json={**given, "pages": {bookmark: 1}})
    [shown] = listed()
    assert (moved["bookmarks"], shown["earlier_version"], shown["page_number"]) == (1, False, 1)
    assert (shown["title"], shown["note"]) == ("Lantern", "Here")

    api("POST", f"/undo/{moved['event_id']}")
    assert [(row["earlier_version"], row["page_number"]) for row in listed()] == [(True, 2)]


def test_a_picture_is_no_recording(db, share, mark):
    mark(share[PICTURE])

    assert count(db, Moment) == 0
    assert db.get(DocumentInfo, share[PICTURE].content_id) is None
    assert count(db, Note) == 0
