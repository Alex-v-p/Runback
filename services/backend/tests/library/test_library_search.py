"""Search over names, games, pages and the owner's own words, taken literally."""

import logging

import pytest
from sqlalchemy import text as sql

from runback.core import clock
from runback.games.models import GameAlias
from runback.library.search_words import make_snippet, read_words
from runback.sources.models import Content

PDF = "Recordings/2025/Terraria/Run B/Notes/Field notes.pdf"
RUN_A = "Recordings/2024/Terraria/Run A"


@pytest.fixture
def find(api):
    def find(text: str, group: str, **filters):
        return api.get(f"/search/{group}", q=text, **filters)["items"]

    return find


def paths(hits: list[dict]) -> list[str]:
    return sorted(f"{hit['item']['source']['key']}/{hit['item']['path']}" for hit in hits)


def test_names_match_whatever_their_case_and_separators(find, share):
    assert len([hit for hit in find("minecraft", "names") if hit["kind"] == "folder"]) == 6
    assert {hit["item"]["name"] for hit in find("beatsaber", "names")} == {"Beat Saber", "BeatSaber"}
    assert {hit["item"]["name"] for hit in find("mario kart", "names")} == {"MarioKart", "MarioKartWorld"}


def test_a_part_of_a_name_is_enough(find, share):
    hits = paths(find("terraria", "names"))

    assert "Recordings-Archive/MedalTVTerrariadotnet200102031425.recovered-20010405.mkv" in hits
    assert {"Recordings/2024/Terraria", "Recordings/2025/Terraria"} <= set(hits)


def test_a_number_is_a_word_of_its_own(find, share):
    folder = share["Recordings/2024"].id

    assert len(find("session 2", "names")) == 3
    assert paths(find("session 2", "names", folder_id=folder)) == [f"{RUN_A}/Session 2.mp4"]
    assert find("2 session", "names") != []


def test_the_best_name_comes_first_on_every_page(api, build):
    source = build.source("Clips")

    for name in ["My Harbor", "Harbor", "Harbor 10", "Harbor 9", "Bay with a harbor"]:
        build.folder(source, name)

    first = api.get("/search/names", q="harbor", limit=3)
    second = api.get("/search/names", q="harbor", limit=3, cursor=first["next_cursor"])

    assert [hit["item"]["name"] for hit in first["items"] + second["items"]] == [
        "Harbor",
        "Harbor 9",
        "Harbor 10",
        "Bay with a harbor",
        "My Harbor",
    ]
    assert first["total"] == 5


def test_pages_and_names_are_different_results(api, share):
    groups = {group["group"]: group for group in api.get("/search", q="lookout")["groups"]}

    assert [hit["item"]["name"] for hit in groups["names"]["hits"]] == ["Lookout.png", "Lookout.png"]
    assert [(hit["kind"], hit["page_number"]) for hit in groups["text"]["hits"]] == [("page", 1), ("page", 2)]


def test_a_page_is_found_across_a_line_break_and_shows_where(find, share):
    [hit] = find("copper lantern at the east lookout", "text")
    snippet = hit["snippet"]
    marked = [snippet["text"][mark["start"] : mark["end"]] for mark in snippet["highlights"]]

    assert (hit["page_number"], hit["text_source"]) == (2, "embedded")
    assert hit["item"]["id"] == str(share[PDF].id)
    assert hit["item"]["parent_id"] == str(share[PDF].parent_id)
    assert marked == ["copper lantern at the east lookout"]


def test_a_part_of_a_word_on_a_page_is_enough(find, share):
    assert [hit["page_number"] for hit in find("anter", "text")] == [2]


def test_recognised_text_in_an_image_says_so(find, share, build):
    image = share[f"{RUN_A}/Images/Lookout.png"]
    build.pages(image.content_id, ["Tavern of the seven owls"], "ocr")
    [hit] = find("seven owls", "text")

    assert (hit["kind"], hit["text_source"], hit["page_number"]) == ("image_text", "ocr", None)


def test_a_page_with_two_texts_is_one_hit_from_the_embedded_one(find, share, build):
    build.pages(share[PDF].content_id, ["Field notes", "copper lantern and a sextant"], "ocr")

    assert [hit["text_source"] for hit in find("copper lantern", "text")] == ["embedded"]
    assert [hit["text_source"] for hit in find("sextant", "text")] == ["ocr"]


def test_a_page_in_two_copies_of_a_file_is_one_hit(api, share, build):
    content = build.db.get_one(Content, share[PDF].content_id)
    build.file(share.sources["Recordings"], "2024/Copy.pdf", content=content)

    assert api.get("/search/text", q="copper")["total"] == 1


def test_filters_narrow_a_search(find, share):
    assert paths(find("lookout", "names", year=2024)) == [f"{RUN_A}/Images/Lookout.png"]
    assert find("lookout", "text", year=2024) == []


@pytest.mark.parametrize(
    "text", ["", "%", "_", '"', '""', "'", "\\", "-", "zzz nothing", "a" * 2000, "( & | !", "\0"]
)
def test_special_characters_match_nothing_by_themselves(api, share, text: str):
    groups = api.get("/search", q=text)["groups"]
    by_name = {group["group"]: group["total"] for group in groups}

    # Without any words the filters alone decide which names are listed.
    assert by_name.pop("names") == (99 if text.strip("\0") == "" else 0)
    assert set(by_name.values()) == {0}


@pytest.mark.parametrize("text", ["-lookout", "lookout OR nothing", "100% _"])
def test_words_do_not_work_as_operators(find, share, text: str):
    assert len(find(text, "text")) <= 2
    assert all("ookout" in hit["snippet"]["text"] for hit in find(text, "text"))


def test_a_game_is_found_by_title_alias_and_merged_title(find, share, build):
    game = share.games["Terraria"]
    build.db.add(
        GameAlias(
            game_id=game.id, alias="Earth Block", alias_key="earthblock", origin="owner", state="accepted"
        )
    )
    build.db.add(
        GameAlias(game_id=game.id, alias="Wrong", alias_key="wrong", origin="suggested", state="rejected")
    )
    old = build.game("Terra Classic")
    old.merged_into_id = game.id
    build.db.flush()

    for text, matched_name in [
        ("terraria", None),
        ("earth block", "Earth Block"),
        ("classic", "Terra Classic"),
    ]:
        [hit] = find(text, "games")
        assert (hit["game"]["id"], hit["game"]["title"]) == (str(game.id), "Terraria")
        assert hit["matched_name"] == matched_name

    assert find("wrong", "games") == []


def test_the_owners_words_are_results_of_their_own(api, find, share):
    video, picture, pdf = share[f"{RUN_A}/Session 10.mp4"], share[f"{RUN_A}/Images/Lookout.png"], share[PDF]
    api(
        "POST",
        "/bookmarks",
        json={"content_id": str(video.content_id), "position_ms": 9000, "title": "Marigold"},
    )
    api("POST", "/bookmarks", json={"entry_id": str(pdf.id), "page_number": 2, "note": "about the peregrine"})
    note = api("POST", "/notes", json={"entry_id": str(picture.id), "body": "Compare with the obelisk"})[
        "note"
    ]
    recording = api.get(f"/items/{video.id}")["item"]["recording_id"]
    api("POST", "/notes", json={"recording_id": recording, "body": "Windmill run"})

    [second] = find("marigold", "bookmarks")
    [page] = find("peregrine", "bookmarks")
    [on_picture] = find("obelisk", "notes")
    [on_video] = find("windmill", "notes")

    assert (second["bookmark"]["position_ms"], second["item"]["id"]) == (9000, str(video.id))
    assert (page["page_number"], page["item"]["id"]) == (2, str(pdf.id))
    assert on_picture["item"]["id"] == str(picture.id)
    assert on_video["note"]["recording_id"] == recording

    api("DELETE", f"/notes/{note['id']}")
    assert find("obelisk", "notes") == []


def test_nothing_of_a_hidden_file_is_found(api, find, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    api(
        "POST",
        "/bookmarks",
        json={"content_id": str(entry.content_id), "position_ms": 9000, "title": "Marigold"},
    )
    entry.hidden_at = clock.now()
    share[PDF].hidden_at = clock.now()
    build.db.flush()

    assert len(find("session 2", "names")) == 2
    assert find("marigold", "bookmarks") == []
    assert find("copper", "text") == []
    assert len(find("marigold", "bookmarks", hidden_only=True)) == 1
    assert {hit["title"] for hit in api.get("/quick-open", q="session")} == {
        "Session 2.mp4",
        "Session 10.mp4",
    }


def test_a_search_for_hidden_files_lists_nothing_else(api, share, build):
    entry = share[f"{RUN_A}/Session 2.mp4"]
    entry.hidden_at = clock.now()
    build.db.flush()
    by_game_name = {group["group"]: group for group in _groups(api, "terraria")}
    by_file_name = {group["group"]: group for group in _groups(api, "session")}

    assert {name: group["total"] for name, group in by_game_name.items()} == dict.fromkeys(by_game_name, 0)
    assert [hit["item"]["id"] for hit in by_file_name.pop("names")["hits"]] == [str(entry.id)]
    assert {group["total"] for group in by_file_name.values()} == {0}


def _groups(api, text: str) -> list[dict]:
    groups: list[dict] = api.get("/search", q=text, hidden_only=True)["groups"]

    return groups


def test_a_recording_is_found_by_the_title_the_owner_gave_it(api, share, build):
    entry = share[f"{RUN_A}/Session 10.mp4"]
    build.recording(entry).title = "The red harbour"
    build.file(share.sources["Recordings"], "2024/Old red harbour.txt")
    build.file(share.sources["Recordings"], "2024/Red things of the harbour.txt")
    build.db.flush()
    [quick] = api.get("/quick-open", q="red harbour")
    first = api.get("/search/names", q="red harbour", limit=2)
    second = api.get("/search/names", q="red harbour", limit=2, cursor=first["next_cursor"])
    hits = first["items"] + second["items"]

    assert quick["id"] == str(build.recording(entry).id)
    assert first["total"] == 3
    # The title ranks like a name would.
    assert [(hit["item"]["name"], hit["matched_name"]) for hit in hits] == [
        ("Old red harbour.txt", None),
        ("Session 10.mp4", "The red harbour"),
        ("Red things of the harbour.txt", None),
    ]
    assert (
        api.get("/search/names", q="session 10", folder_id=entry.parent_id)["items"][0]["matched_name"]
        is None
    )

    entry.hidden_at = clock.now()
    build.db.flush()
    assert api.get("/search/names", q="red harbour")["total"] == 2


def test_a_title_matches_the_way_a_name_does(api, share, build):
    entry = share[f"{RUN_A}/Session 10.mp4"]
    build.recording(entry).title = "Harbour, session 12"
    build.db.flush()

    def found(text: str) -> list[bool]:
        """In the full search and in quick open."""
        names = api.get("/search/names", q=text)["items"]
        quick = api.get("/quick-open", q=text)

        return [
            str(entry.id) in [hit["item"]["id"] for hit in names],
            str(build.recording(entry).id) in [hit["id"] for hit in quick],
        ]

    assert found("session 2") == [False, False]
    assert found("2 harbour") == [False, False]
    assert found("12 harbour") == [True, True]
    assert found('"session 12" harbour') == [True, True]
    assert found('"harbour, session"') == [True, True]


def test_an_offline_source_stays_searchable(api, find, share, build):
    share.sources["Recordings-Archive"].health = "offline"
    build.db.flush()
    hits = find("minecraft", "names", source_id=share.sources["Recordings-Archive"].id)

    assert {hit["item"]["availability"] for hit in hits} == {"offline"}


def test_search_words_stay_out_of_logs_and_history(api, share, build, caplog):
    word = "zebrafish-7431"

    with caplog.at_level(logging.DEBUG):
        api.get("/search", q=word)
        api.get("/quick-open", q=word)
        saved = api("POST", "/saved-searches", json={"name": "Fish", "search": {"q": word}})["saved_search"]
        api("DELETE", f"/saved-searches/{saved['id']}")

    # The test client logs its own requests; the app must not.
    logged = [record.getMessage() for record in caplog.records if not record.name.startswith("httpx")]
    history = build.db.scalars(sql("SELECT activity_event::text FROM activity_event")).all()

    assert not any(word in line for line in logged)
    assert history
    assert not any(word in line for line in history)


# ---------------------------------------------------------------- quick open


def test_quick_open_mixes_games_folders_recordings_and_saved_searches(api, share):
    api("POST", "/saved-searches", json={"name": "Terraria at night", "search": {"q": "night"}})
    hits = api.get("/quick-open", q="terraria", limit=50)
    kinds = [hit["kind"] for hit in hits]

    assert kinds == ["game", "folder", "folder", "saved_search", "recording"]
    assert hits[0]["id"] == str(share.games["Terraria"].id)
    assert hits[-1]["path"].endswith(".mkv")


def test_quick_open_lists_a_recording_once(api, share, build):
    entry = share[f"{RUN_A}/Session 10.mp4"]
    build.pair(entry, share[f"{RUN_A}/Mobile/Session 10.mp4"])
    recording = build.recording(entry)
    recording.title = "Session 10, the red one"
    build.db.flush()

    assert [hit["id"] for hit in api.get("/quick-open", q="session 10")] == [str(recording.id)]


# ---------------------------------------------------------------- saved searches


def test_a_saved_search_runs_again_with_the_same_settings(api, share, build):
    folder = str(share[RUN_A].id)
    search = {
        "q": "session",
        "filters": {"folder_id": folder, "media_kind": ["video"], "min_height": 270},
        "sort": "name",
        "direction": "desc",
    }
    saved = api("POST", "/saved-searches", json={"name": "Run A", "search": search})["saved_search"]
    build.db.expire_all()
    loaded = api.get(f"/saved-searches/{saved['id']}")["search"]
    given = {name: value for name, value in loaded["filters"].items() if value not in (None, [], False)}

    def run() -> list[str]:
        hits = api.get(
            "/search/names", q=loaded["q"], sort=loaded["sort"], direction=loaded["direction"], **given
        )

        return [hit["item"]["name"] for hit in hits["items"]]

    assert given == search["filters"]
    assert run() == ["Session 10.mp4", "Session 2.mp4"]

    build.video(share.sources["Recordings"], "2024/Terraria/Run A/Session 11.mp4")
    assert run() == ["Session 11.mp4", "Session 10.mp4", "Session 2.mp4"]


def test_a_saved_search_can_be_renamed_and_removed(api, db):
    saved = api("POST", "/saved-searches", json={"name": "Old", "search": {"q": "x"}})["saved_search"]
    api("PATCH", f"/saved-searches/{saved['id']}", json={"name": "New"})
    assert [row["name"] for row in api.get("/saved-searches")] == ["New"]

    api("DELETE", f"/saved-searches/{saved['id']}")
    assert api.get("/saved-searches") == []
    api.get(f"/saved-searches/{saved['id']}", 404)


# ---------------------------------------------------------------- snippets


def test_a_snippet_shows_the_words_around_the_match():
    text = "before " * 50 + "the red LANTERN burns " + "after " * 50
    snippet = make_snippet(text, read_words("red lantern"))
    [mark] = snippet.highlights

    assert snippet.text[mark.start : mark.end] == "red LANTERN"
    assert snippet.text.startswith("…before")
    assert snippet.text.endswith("after…")
    assert len(snippet.text) < 220
