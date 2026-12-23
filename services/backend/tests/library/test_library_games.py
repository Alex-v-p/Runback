"""Games as collections over years and sources."""

from runback.core import clock


def test_a_game_brings_its_files_of_all_years_together(api, share):
    page = api.get("/games")
    games = {game["title"]: game for game in page["items"]}
    terraria = games["Terraria"]

    assert list(games) == ["Minecraft", "Terraria"]
    assert page["unmatched_files"] == 1
    assert (terraria["years"], terraria["counts"]["files"], terraria["counts"]["videos"]) == (
        [2024, 2025],
        8,
        4,
    )
    assert terraria["counts"]["suggested_files"] == 8
    assert len(games["Minecraft"]["source_ids"]) == 2


def test_a_game_counts_each_year_and_source(api, share):
    detail = api.get(f"/games/{share.games['Minecraft'].id}")
    years = {(row["year"], row["source_id"]): row["files"] for row in detail["by_year"] if row["files"]}
    archive = str(share.sources["Recordings-Archive"].id)

    assert years == {(2020, archive): 1, (2023, archive): 1}


def test_a_merged_game_is_the_game_it_became(api, share, build):
    old, new = share.games["Minecraft"], share.games["Terraria"]
    old.merged_into_id = new.id
    build.db.flush()

    assert [(game["title"], game["counts"]["files"]) for game in api.get("/games")["items"]] == [
        ("Terraria", 10)
    ]
    assert api.get(f"/games/{old.id}")["game"]["id"] == str(new.id)
    assert api.get("/items", game_id=old.id, kind="file", with_total=True)["total"] == 10


def test_a_game_without_files_stays_but_a_hidden_one_goes(api, share, build):
    build.game("Genshin", share["Recordings/2025"])

    for entry in (share["Recordings-Archive/2020/minecraft/Thumbnail.jpg"],):
        entry.hidden_at = clock.now()

    build.db.flush()
    games = {game["title"]: game["counts"] for game in api.get("/games")["items"]}
    assert (games["Genshin"]["files"], games["Genshin"]["folders"]) == (0, 1)
    assert games["Minecraft"]["files"] == 1

    for source in share.sources.values():
        source.removed_at = clock.now()

    build.db.flush()
    assert api.get("/games")["items"] == []


def test_a_game_with_only_hidden_files_is_not_found_by_name(api, share, build):
    for source in share.sources.values():
        source.removed_at = clock.now()

    build.game("Terra Nova")
    build.db.flush()

    assert [hit["game"]["title"] for hit in api.get("/search/games", q="terra")["items"]] == ["Terra Nova"]
    assert [hit["title"] for hit in api.get("/quick-open", q="terra")] == ["Terra Nova"]


def test_a_removed_game_is_not_shown(api, build):
    game = build.game("Terra Nova")
    game.origin = "owner"
    game.removed_at = clock.now()
    build.db.flush()

    assert api.get("/games")["items"] == []
    assert api.get("/search/games", q="terra")["items"] == []
    assert api.get("/quick-open", q="terra") == []
    api.get(f"/games/{game.id}", 404)


def test_games_are_paged_in_natural_order(api, build):
    source = build.source("Clips")

    for number in (10, 9, 1):
        build.game(f"Quest {number}", build.video(source, f"{number}.mp4"))

    first = api.get("/games", limit=2)
    second = api.get("/games", limit=2, cursor=first["next_cursor"])

    assert [game["title"] for game in first["items"] + second["items"]] == ["Quest 1", "Quest 9", "Quest 10"]
    assert first["total"] == 3


def test_an_unknown_game_is_not_found(api, db):
    api.get("/games/00000000-0000-7000-8000-000000000000", 404)
