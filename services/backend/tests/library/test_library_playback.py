"""Positions, copies on one timeline, continue watching, the next session and stable links."""

import pytest
from sqlalchemy import select

from runback.core import clock
from runback.games.models import Recording
from runback.library.timeline import Length
from runback.media.models import MediaProbe, ReadableRange

RUN_A = "Recordings/2024/Terraria/Run A"
SESSION_2 = f"{RUN_A}/Session 2.mp4"
SESSION_10 = f"{RUN_A}/Session 10.mp4"
MOBILE = f"{RUN_A}/Mobile/Session 10.mp4"


@pytest.fixture
def watch(api):
    def watch(entry, position_ms: int, **more):
        return api("PUT", f"/positions/{entry.content_id}", json={"position_ms": position_ms, **more})

    return watch


@pytest.fixture
def watching(api):
    return lambda: [item["item"]["name"] for item in api.get("/continue-watching")["items"]]


# ---------------------------------------------------------------- finished


@pytest.mark.parametrize(
    ("length", "position_ms", "finished"),
    [
        (Length(32_000), 30_400, False),
        (Length(32_000), 30_401, True),
        (Length(5 * 3_600_000), 5 * 3_600_000 - 30_000, False),
        (Length(5 * 3_600_000), 5 * 3_600_000 - 29_999, True),
        (Length(7_133), 7_133, True),
        (Length(7_133), 5_000, False),
        (Length(None), 90_000, False),
        # The last 12 seconds cannot be read: the end is at 20 s.
        (Length(32_000, [(20_000, 32_000)]), 18_900, False),
        (Length(32_000, [(20_000, 32_000)]), 19_100, True),
        (Length(32_000, [(20_000, 32_000), (25_000, 32_000)]), 20_000, True),
        # Damage in the middle is skipped, so it is not something left to watch.
        (Length(100_000, [(50_000, 98_000)]), 50_000, True),
    ],
)
def test_finished_depends_on_what_is_left_to_play(length: Length, position_ms: int, finished: bool):
    assert length.is_finished(position_ms) is finished


def test_continue_watching_lists_what_was_started_and_not_finished(share, watch, watching):
    seen = {}

    for position_ms in (5_000, 9_999, 12_000, 29_000, 31_000):
        watch(share[SESSION_2], position_ms)
        seen[position_ms] = watching()

    assert seen == {5_000: [], 9_999: [], 12_000: ["Session 2.mp4"], 29_000: ["Session 2.mp4"], 31_000: []}


def test_a_short_or_damaged_video_does_not_stay_unfinished(share, build, watch, watching):
    short = share["Recordings-Archive/2023/Minecraft/Session 2.mp4"]
    assert watch(short, 7_133)["finished"] is True

    damaged = share[SESSION_2]
    build.db.add(
        ReadableRange(
            content_id=damaged.content_id, start_ms=20_000, end_ms=32_000, state="failed", method="test"
        )
    )
    build.db.flush()
    assert watch(damaged, 20_000)["finished"] is True

    # The player reached the last frame a little before the stated end.
    assert watch(share[SESSION_10], 30_000, ended=True)["finished"] is True
    assert watching() == []


def test_a_position_never_lies_beyond_the_end(share, watch):
    assert watch(share[SESSION_2], 99_000)["position_ms"] == 32_000


def test_the_player_says_the_length_while_the_app_does_not_know_it(share, build, watch):
    build.db.get_one(MediaProbe, share[SESSION_2].content_id).duration_ms = None
    build.db.flush()

    assert watch(share[SESSION_2], 31_000)["finished"] is False
    assert watch(share[SESSION_2], 31_000, duration_ms=32_000)["finished"] is True


def test_watching_puts_an_item_in_the_recent_list(api, share, watch):
    watch(share[SESSION_10], 20_000)

    assert api.get(f"/positions/{share[SESSION_10].content_id}")["position_ms"] == 20_000
    assert [row["item"]["name"] for row in api.get("/recent")["items"]] == ["Session 10.mp4"]


def test_a_removed_item_comes_back_when_it_is_played_again(api, share, build, watch, watching):
    entry = share[SESSION_2]
    recording = build.recording(entry).id
    watch(entry, 12_000)
    api("DELETE", f"/continue-watching/{recording}")

    assert watching() == []
    assert api.get(f"/positions/{entry.content_id}")["position_ms"] == 12_000

    # Opening the page saves the same place again, which is not playing.
    watch(entry, 12_000)
    assert watching() == []

    watch(entry, 13_000)
    assert watching() == ["Session 2.mp4"]

    api("DELETE", f"/continue-watching/{recording}")
    api("PUT", f"/continue-watching/{recording}")
    assert watching() == ["Session 2.mp4"]


def test_continue_watching_is_paged_last_watched_first(api, share, watch):
    for path in (SESSION_2, SESSION_10, "Recordings/2025/Terraria/Run B/Session 2.mp4"):
        watch(share[path], 12_000)

    first = api.get("/continue-watching", limit=2)
    second = api.get("/continue-watching", limit=2, cursor=first["next_cursor"])

    assert [item["item"]["path"] for item in first["items"] + second["items"]] == [
        "2025/Terraria/Run B/Session 2.mp4",
        "2024/Terraria/Run A/Session 10.mp4",
        "2024/Terraria/Run A/Session 2.mp4",
    ]


def test_hidden_and_missing_files_are_not_in_continue_watching(share, build, watch, watching):
    watch(share[SESSION_2], 12_000)
    watch(share[SESSION_10], 12_000)
    share[SESSION_2].hidden_at = clock.now()
    entry = share[SESSION_10]
    entry.presence = "missing"
    build.db.flush()

    assert watching() == []


# ---------------------------------------------------------------- copies


def test_copies_share_a_position_only_after_their_alignment_is_checked(api, share, build, watch, watching):
    original, mobile = share[SESSION_10], share[MOBILE]
    watch(original, 12_000)
    assert api.get(f"/positions/{mobile.content_id}") is None

    build.pair(original, mobile, alignment="unverified")
    assert api.get(f"/positions/{mobile.content_id}") is None

    build.rendition(mobile).alignment = "verified"
    build.db.flush()
    assert api.get(f"/positions/{mobile.content_id}")["position_ms"] == 12_000

    watch(mobile, 20_000)
    shared = api.get(f"/positions/{original.content_id}")
    assert (shared["position_ms"], shared["watched_content_id"]) == (20_000, str(mobile.content_id))
    assert len(watching()) == 1


def test_dismissing_does_not_make_an_old_position_the_latest(api, share, build, watch):
    original, mobile = share[SESSION_10], share[MOBILE]
    build.pair(original, mobile)
    watch(original, 12_000)
    watch(mobile, 20_000)
    recording = build.recording(original).id
    api("DELETE", f"/continue-watching/{recording}")

    assert api.get(f"/positions/{original.content_id}")["position_ms"] == 20_000


def test_a_rejected_alignment_keeps_positions_apart(api, share, build, watch, watching):
    build.pair(share[SESSION_10], share[MOBILE], alignment="rejected")
    watch(share[SESSION_10], 12_000)
    watch(share[MOBILE], 20_000)

    assert api.get(f"/positions/{share[SESSION_10].content_id}")["position_ms"] == 12_000
    assert len(watching()) == 2


def test_a_shifted_copy_shifts_the_position(api, share, build, watch):
    # The copy starts 5 seconds into the recording.
    build.pair(share[SESSION_10], share[MOBILE], offset_ms=5_000)
    watch(share[SESSION_10], 12_000)
    assert api.get(f"/positions/{share[MOBILE].content_id}")["position_ms"] == 7_000

    watch(share[MOBILE], 10_000)
    assert api.get(f"/positions/{share[SESSION_10].content_id}")["position_ms"] == 15_000

    # A second that the copy does not show is no place to resume it: its own position is.
    watch(share[SESSION_10], 2_000)
    assert api.get(f"/positions/{share[MOBILE].content_id}")["position_ms"] == 10_000


def test_finishing_one_copy_finishes_the_recording(share, build, watch, watching):
    build.pair(share[SESSION_10], share[MOBILE])
    watch(share[SESSION_10], 12_000)
    watch(share[MOBILE], 31_500)

    assert watching() == []


@pytest.mark.parametrize("gone", ["hidden", "missing"])
@pytest.mark.parametrize("watched_original_before", [True, False])
def test_a_recording_stays_listed_when_the_watched_copy_is_gone(
    api, share, build, watch, gone: str, watched_original_before: bool
):
    original, mobile = share[SESSION_10], share[MOBILE]
    build.pair(original, mobile, offset_ms=5_000)

    if watched_original_before:
        watch(original, 12_000)

    watch(mobile, 20_000)

    if gone == "hidden":
        mobile.hidden_at = clock.now()
    else:
        mobile.presence = "missing"

    build.db.flush()
    [listed] = api.get("/continue-watching")["items"]

    assert (listed["item"]["id"], listed["position_ms"]) == (str(original.id), 25_000)


def test_an_unchecked_or_shorter_copy_does_not_replace_the_watched_one(share, build, watch, watching):
    original = share[SESSION_10]
    build.pair(original, share[MOBILE], alignment="unverified")
    excerpt = build.video(share.sources["Recordings"], "2024/Excerpt.mp4", duration_ms=8_000)
    build.pair(original, excerpt)
    watch(original, 12_000)
    assert watching() == ["Session 10.mp4"]

    original.hidden_at = clock.now()
    build.db.flush()
    assert watching() == []


@pytest.mark.parametrize(("position_ms", "ended"), [(32_000, False), (30_000, True)])
def test_the_end_of_a_copy_with_a_slightly_other_length_is_the_end(
    api, share, build, watch, position_ms: int, ended: bool
):
    original, mobile = share[SESSION_10], share[MOBILE]
    build.db.get_one(MediaProbe, mobile.content_id).duration_ms = 31_967
    build.db.flush()
    watch(mobile, 12_000)
    build.pair(original, mobile)
    watch(original, position_ms, ended=ended)
    resume = api.get(f"/positions/{mobile.content_id}")

    assert (resume["position_ms"], resume["finished"]) == (min(position_ms, 31_967), True)


def test_a_place_just_after_an_excerpt_is_not_its_end(api, share, build, watch):
    original = share[SESSION_10]
    excerpt = build.video(share.sources["Recordings"], "2024/Excerpt.mp4", duration_ms=15_000)
    build.pair(original, excerpt)
    watch(original, 15_500)
    assert api.get(f"/positions/{excerpt.content_id}") is None

    # And the end of the excerpt is not the end of the recording.
    watch(excerpt, 15_000)
    assert api.get(f"/positions/{original.content_id}")["finished"] is False


@pytest.fixture
def excerpt(share, build):
    """Seconds 10 to 20 of Session 10, which takes 32 seconds."""
    entry = build.video(share.sources["Recordings"], "2024/Excerpt.mp4", duration_ms=10_000)
    build.pair(share[SESSION_10], entry, offset_ms=10_000)

    return entry


def test_after_an_excerpt_the_recording_goes_on_in_the_original(api, share, build, watch, excerpt):
    original = share[SESSION_10]
    watch(original, 12_000)
    assert watch(excerpt, 10_000)["finished"] is True

    [listed] = api.get("/continue-watching")["items"]
    assert (listed["item"]["id"], listed["position_ms"]) == (str(original.id), 20_000)

    api("DELETE", f"/continue-watching/{build.recording(original).id}")
    assert api.get("/continue-watching")["items"] == []


def test_after_an_excerpt_a_full_copy_replaces_a_missing_original(api, share, build, watch, excerpt):
    original, mobile = share[SESSION_10], share[MOBILE]
    watch(excerpt, 10_000)
    original.presence = "missing"
    build.db.flush()
    # Nothing is left that shows the rest.
    assert api.get("/continue-watching")["items"] == []

    build.pair(original, mobile)
    [listed] = api.get("/continue-watching")["items"]
    assert (listed["item"]["id"], listed["position_ms"]) == (str(mobile.id), 20_000)


def test_an_excerpt_up_to_the_end_finishes_the_recording(share, build, watch, watching):
    last_part = build.video(share.sources["Recordings"], "2024/Last part.mp4", duration_ms=12_000)
    build.pair(share[SESSION_10], last_part, offset_ms=20_000)
    watch(share[SESSION_10], 12_000)
    watch(last_part, 12_000)

    assert watching() == []


# ---------------------------------------------------------------- playthroughs


def test_the_next_session_follows_the_order_of_the_playthrough(api, share, build):
    first, second = share[SESSION_2], share[SESSION_10]
    last = share["Recordings/2025/Terraria/Run B/Session 2.mp4"]
    build.playthrough(share.games["Terraria"], last, second, first)

    def neighbours(entry) -> list[str | None]:
        recording = api.get(f"/recordings/{build.recording(entry).id}")

        return [recording[side] and recording[side]["item"]["path"] for side in ("previous", "next")]

    assert neighbours(first) == [None, "2024/Terraria/Run A/Session 10.mp4"]
    # Also over the end of a year.
    assert neighbours(second) == ["2024/Terraria/Run A/Session 2.mp4", "2025/Terraria/Run B/Session 2.mp4"]

    build.recording(last).position = 1
    second.hidden_at = clock.now()
    build.db.flush()
    assert neighbours(last) == [None, "2024/Terraria/Run A/Session 2.mp4"]
    assert neighbours(first) == ["2025/Terraria/Run B/Session 2.mp4", None]


def test_without_a_playthrough_there_is_no_next_session(api, share, build, watch):
    watch(share[SESSION_2], 32_000)
    recording = api.get(f"/recordings/{build.recording(share[SESSION_2]).id}")

    assert (recording["previous"], recording["next"]) == (None, None)
    assert api.get("/next-sessions") == []


def test_a_finished_session_offers_the_one_after_it(api, share, build, watch):
    build.playthrough(share.games["Terraria"], share[SESSION_2], share[SESSION_10])
    watch(share[SESSION_2], 12_000)
    assert api.get("/next-sessions") == []

    watch(share[SESSION_2], 32_000)
    [offer] = api.get("/next-sessions")
    assert offer["next"]["item"]["name"] == "Session 10.mp4"
    assert offer["finished_recording_id"] == str(build.recording(share[SESSION_2]).id)

    watch(share[SESSION_10], 12_000)
    assert api.get("/next-sessions") == []


def test_a_short_look_at_the_next_session_keeps_it_offered(api, share, build, watch):
    build.playthrough(share.games["Terraria"], share[SESSION_2], share[SESSION_10])
    watch(share[SESSION_2], 32_000)

    watch(share[SESSION_10], 3_000)

    [offer] = api.get("/next-sessions")
    assert offer["next"]["item"]["name"] == "Session 10.mp4"

    watch(share[SESSION_10], 12_000)
    assert api.get("/next-sessions") == []
    assert len(api.get("/continue-watching")["items"]) == 1


def test_a_short_look_at_the_finished_session_keeps_the_offer(api, share, build, watch):
    build.playthrough(share.games["Terraria"], share[SESSION_2], share[SESSION_10])
    watch(share[SESSION_2], 32_000)

    watch(share[SESSION_2], 3_000)

    [offer] = api.get("/next-sessions")
    assert offer["next"]["item"]["name"] == "Session 10.mp4"


def test_an_excerpt_does_not_finish_a_session(api, share, build, watch, excerpt):
    first, second = share[SESSION_2], share[SESSION_10]
    last = share["Recordings/2025/Terraria/Run B/Session 2.mp4"]
    build.playthrough(share.games["Terraria"], first, second, last)
    watch(excerpt, 10_000)
    assert api.get("/next-sessions") == []

    # Session 10 was not watched to its end, so it still comes after Session 2.
    watch(first, 32_000)
    [offer] = api.get("/next-sessions")
    assert offer["next"]["item"]["name"] == "Session 10.mp4"

    watch(second, 32_000)
    [offer] = api.get("/next-sessions")
    assert offer["next"]["item"]["path"] == "2025/Terraria/Run B/Session 2.mp4"


def test_a_recording_that_was_finished_once_stays_so(share, build, watch):
    session = share[SESSION_2]
    recording = build.recording(session)
    watch(session, 20_000)
    build.db.refresh(recording)
    assert recording.ever_finished is False

    watch(session, 32_000)
    assert watch(session, 0)["finished"] is False

    build.db.refresh(recording)
    assert recording.ever_finished is True


def test_the_end_of_an_excerpt_finishes_only_its_own_recording(share, build, watch, excerpt):
    shown, version = build.recording(share[SESSION_10]), build.rendition(excerpt)
    own = build.db.scalars(select(Recording).where(Recording.merged_into_id == shown.id)).one()
    version.home_recording_id = own.id
    build.db.flush()

    watch(excerpt, 10_000)

    for recording in (shown, own):
        build.db.refresh(recording)

    assert (shown.ever_finished, own.ever_finished) == (False, True)


@pytest.mark.parametrize(("alignment", "is_finished"), [("verified", True), ("unverified", False)])
def test_the_end_of_a_whole_copy_counts_when_it_was_compared(
    share, build, watch, alignment: str, is_finished: bool
):
    build.pair(share[SESSION_10], share[MOBILE], alignment=alignment)
    shown = build.recording(share[SESSION_10])

    watch(share[MOBILE], 32_000)

    build.db.refresh(shown)
    assert shown.ever_finished is is_finished


# ---------------------------------------------------------------- recordings and links


def test_a_recording_lists_its_versions_and_where_they_are(api, share, build, watch):
    old = build.pair(share[SESSION_10], share[MOBILE])
    watch(share[MOBILE], 12_000)
    recording = api.get(f"/recordings/{old.id}")

    assert recording["recording_id"] == str(build.recording(share[SESSION_10]).id)
    assert recording["preferred_content_id"] == str(share[SESSION_10].content_id)
    assert [
        (
            version["role"],
            version["shares_timeline"],
            version["places"][0]["path"],
            version["resume"]["position_ms"],
        )
        for version in recording["versions"]
    ] == [
        ("original", True, "2024/Terraria/Run A/Session 10.mp4", 12_000),
        ("copy", True, "2024/Terraria/Run A/Mobile/Session 10.mp4", 12_000),
    ]


def test_a_video_without_a_game_has_a_recording(api, share, build):
    loose = share["Recordings-Archive/MedalTVTerrariadotnet200102031425.recovered-20010405.mkv"]
    recording = api.get(f"/recordings/{build.recording(loose).id}")

    assert (recording["game_id"], recording["hidden"]) == (None, False)


@pytest.fixture
def follow(api):
    def follow(recording_id, content_id, position_ms: int = 9_000):
        return api.get(f"/recordings/{recording_id}/link", content_id=content_id, position_ms=position_ms)

    return follow


def test_a_link_survives_a_move_a_merge_and_its_undoing(follow, share, build):
    mobile = share[MOBILE]
    made_in = build.recording(mobile).id
    build.move(mobile, share.sources["Recordings"], "2024/Renamed.mp4")
    assert follow(made_in, mobile.content_id)["item"]["name"] == "Renamed.mp4"

    old = build.pair(share[SESSION_10], mobile)
    merged = follow(made_in, mobile.content_id)
    assert merged["recording_id"] == str(build.recording(share[SESSION_10]).id)
    assert (merged["state"], merged["content_id"], merged["position_ms"]) == (
        "ok",
        str(mobile.content_id),
        9_000,
    )

    build.unpair(mobile, old)
    assert follow(made_in, mobile.content_id)["recording_id"] == str(made_in)


def test_a_link_uses_another_copy_only_with_a_checked_offset(follow, share, build):
    original, mobile = share[SESSION_10], share[MOBILE]
    recording = build.recording(original).id
    build.pair(original, mobile, offset_ms=2_000)
    mobile.access = "denied"
    build.db.flush()
    link = follow(recording, mobile.content_id)
    assert (link["state"], link["content_id"], link["position_ms"]) == (
        "other_version",
        str(original.content_id),
        11_000,
    )

    build.rendition(mobile).alignment = "unverified"
    build.db.flush()
    link = follow(recording, mobile.content_id)
    assert (link["state"], link["content_id"]) == ("unavailable", str(mobile.content_id))


def test_a_link_never_opens_other_bytes_silently(follow, share, build):
    entry = share[SESSION_2]
    recording, linked = build.recording(entry).id, entry.content_id
    build.replace(entry, build.content("video"))
    link = follow(recording, linked)

    assert (link["state"], link["content_id"], link["item"]["id"]) == ("replaced", str(linked), str(entry.id))


def test_a_link_to_a_missing_file_says_so(follow, share, build):
    entry = share[SESSION_2]
    entry.presence = "missing"
    build.db.flush()

    assert follow(build.recording(entry).id, entry.content_id)["state"] == "missing"


def test_a_hidden_recording_opens_by_its_link(api, follow, share, build):
    entry = share[SESSION_2]
    entry.hidden_at = clock.now()
    build.db.flush()
    recording = build.recording(entry).id

    assert follow(recording, entry.content_id)["item"]["hidden"] is True
    assert api.get(f"/recordings/{recording}")["hidden"] is True


def test_unknown_ids_are_not_found(api, share):
    nothing = "00000000-0000-7000-8000-000000000000"
    api.get(f"/recordings/{nothing}", 404)
    api.get(f"/recordings/{nothing}/link", 404, content_id=nothing)
    api.get(f"/positions/{nothing}", 404)
    # A picture is not a recording and has no position.
    api.get(f"/positions/{share[f'{RUN_A}/Images/Lookout.png'].content_id}", 404)
