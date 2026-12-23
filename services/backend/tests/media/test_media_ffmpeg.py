import http.server
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageChops, ImageStat

from runback.demo import edge_cases_video as edge_cases
from runback.media import process
from runback.media.contracts import MediaToolError, PreviewPlan, ProbeResult, VideoFile
from runback.media.ffmpeg import FFmpegTools
from runback.media.playback import Stream, audio_streams, default_audio_track
from runback.media.process import run_tool
from runback.media.ranges import MAX_LEFT_OUT
from tests.media.conftest import RECOVERED_MKV, RUN_2, RUN_4_DAMAGED, SIGNAL_RIDGE

LIMITS: dict[str, Any] = {"timeout": 60, "max_output_bytes": 10**9}


def video_file(path: Path, probe: ProbeResult) -> VideoFile:
    return VideoFile(path, probe.start_offset_ms, 0, probe.frame_rate)


def difference(first: Path, second: Path) -> float:
    """0 for equal pictures, up to 255."""
    with Image.open(first) as one, Image.open(second) as other:
        delta = ImageChops.difference(one.convert("L"), other.convert("L").resize(one.size))

        return ImageStat.Stat(delta).mean[0]


# ---------------------------------------------------------------- probing


def test_the_facts_of_a_demo_clip(tools: FFmpegTools):
    probe = tools.probe(RUN_2)

    assert probe.container == "mp4"
    assert probe.duration_ms == 32_000
    assert probe.duration_source == "video_stream"
    assert (probe.width, probe.height, probe.frame_rate) == (480, 270, 15)
    assert (probe.video_codec, probe.audio_track_count) == ("h264", 1)
    assert probe.variable_frame_rate is False
    assert probe.chapters == []


def test_the_smaller_copy(tools: FFmpegTools):
    probe = tools.probe(SIGNAL_RIDGE / "derived" / "second-run-mobile.mp4")

    assert (probe.width, probe.height, probe.duration_ms) == (320, 180, 32_000)


def test_a_stream_without_a_length_uses_that_of_the_file(tools: FFmpegTools):
    probe = tools.probe(RECOVERED_MKV)

    assert probe.container == "matroska"
    assert probe.duration_ms == 11_478
    assert probe.duration_source == "container"


def test_every_sound_track_is_listed(tools: FFmpegTools, edge_library: Path):
    probe = tools.probe(edge_library / edge_cases.TWO_SOUND_TRACKS)
    streams = [Stream.model_validate(stream) for stream in probe.streams]

    assert [(track.name, track.language) for track in audio_streams(streams)] == [
        ("Game", "eng"),
        ("Voice chat", "nld"),
    ]
    assert default_audio_track(streams) == 1


@pytest.mark.parametrize("path", [edge_cases.WITH_CHAPTERS, edge_cases.WITH_CHAPTERS_MATROSKA])
def test_chapters_are_read(tools: FFmpegTools, edge_library: Path, path: str):
    chapters = tools.probe(edge_library / path).chapters

    assert [(chapter.start_ms, chapter.title) for chapter in chapters] == [
        (0, "Harbour"),
        (4000, "The lighthouse"),
        (9000, "Storm"),
    ]


def test_a_variable_frame_rate_and_another_codec_are_recognised(tools: FFmpegTools, edge_library: Path):
    assert tools.probe(edge_library / edge_cases.VARIABLE_FRAME_RATE).variable_frame_rate is True
    assert tools.probe(edge_library / edge_cases.IN_HEVC).video_codec == "hevc"


# ---------------------------------------------------------------- files that are not what they seem


@pytest.fixture
def requests() -> Iterator[tuple[int, list[str]]]:
    """A web server that writes down what is asked of it: its port and the list."""
    seen: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.path)
            self.send_error(404)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    yield server.server_port, seen

    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("kind", ["playlist", "concat list", "dash"])
def test_a_list_of_other_files_is_not_followed(tools: FFmpegTools, tmp_path: Path, requests, kind: str):
    port, seen = requests
    address = f"http://127.0.0.1:{port}/clip.ts"
    texts = {
        "playlist": f"#EXTM3U\n#EXT-X-TARGETDURATION:9\n#EXTINF:9,\n{address}\n#EXTINF:9,\nfile://{RUN_2}\n",
        "concat list": f"ffconcat version 1.0\nfile '{RUN_2}'\nfile '{address}'\n",
        "dash": f"<?xml version='1.0'?><MPD><Period><BaseURL>{address}</BaseURL></Period></MPD>",
    }
    disguised = tmp_path / "clip.mp4"
    disguised.write_text(texts[kind], encoding="utf-8")

    with pytest.raises(MediaToolError) as failure:
        tools.probe(disguised)

    assert failure.value.code == "not_a_video"
    assert seen == []


def test_a_name_is_never_an_instruction(tools: FFmpegTools, tmp_path: Path):
    for name in ("-i.mp4", "concat:a|b.mp4", "$(touch hacked).mp4", "a%03d\n;'\".mp4"):
        file = tmp_path / name
        file.write_bytes(RUN_2.read_bytes())

        assert tools.probe(file).duration_ms == 32_000

    assert not list(tmp_path.glob("hacked"))


def test_a_file_that_went_away_is_not_called_damaged(tools: FFmpegTools, tmp_path: Path):
    with pytest.raises(MediaToolError) as failure:
        tools.decode(VideoFile(tmp_path / "gone.mp4", 0, 0), 0, 1000)

    assert failure.value.code == "source_unreadable"


# ---------------------------------------------------------------- limits


def test_a_tool_that_never_ends_is_stopped(stores: Path):
    started = time.monotonic()

    with pytest.raises(MediaToolError) as failure:
        run_tool(["sleep", "60"], scratch_dir=stores / "scratch", timeout=0.3, max_output_bytes=1000)

    assert failure.value.code == "tool_timeout"
    assert time.monotonic() - started < 10
    assert list((stores / "scratch").iterdir()) == []


def test_output_is_limited(stores: Path):
    run = run_tool(["yes"], scratch_dir=stores / "scratch", timeout=20, max_output_bytes=10_000)

    assert run.exit_code != 0
    assert len(run.output) <= 10_000


def test_the_owner_can_stop_a_running_tool(stores: Path, monkeypatch: pytest.MonkeyPatch):
    class Stopped(Exception):
        pass

    def stop() -> None:
        raise Stopped

    monkeypatch.setattr(process, "STOP_CHECK_SECONDS", 0.05)

    with pytest.raises(Stopped):
        run_tool(
            ["sleep", "60"],
            scratch_dir=stores / "scratch",
            timeout=30,
            max_output_bytes=1000,
            check_stop=stop,
        )


# ---------------------------------------------------------------- decoding and pictures


def test_damage_gives_the_same_frames_every_time(tools: FFmpegTools):
    video = VideoFile(RUN_4_DAMAGED, 0, 0)

    first = tools.decode(video, 0, 12_000)
    second = tools.decode(video, 0, 12_000)

    assert first == second
    assert first.reported_errors
    # Never the declared 12 s.
    assert 5000 < first.video[-1].start_ms < 8000


def test_only_the_asked_part_is_read(tools: FFmpegTools, edge_library: Path):
    path = edge_library / edge_cases.LONG_RECORDING
    probe = tools.probe(path)
    part = tools.decode(video_file(path, probe), 600_000, 603_000)

    assert not part.reported_errors
    assert [round(frame.start_ms) for frame in part.video] == [600_000, 601_000, 602_000]
    assert 0 < tools.bytes_read < path.stat().st_size / 2


def test_a_picture_is_the_one_of_its_time(tools: FFmpegTools, tmp_path: Path):
    video = VideoFile(RUN_2, 0, 0)

    exact = tools.extract_frame(video, 9000, tmp_path / "exact.png", max_width=None)
    small = tools.extract_frame(video, 9000, tmp_path / "small.png", max_width=192)
    other = tools.extract_frame(video, 2000, tmp_path / "other.png", max_width=None)

    assert (exact.width, exact.height, exact.at_ms) == (480, 270, 9000)
    assert (small.width, small.height, small.at_ms) == (192, 108, 9000)
    assert other.at_ms == 2000
    assert difference(small.path, exact.path) < difference(small.path, other.path) / 2


def test_no_picture_after_the_readable_end(tools: FFmpegTools, tmp_path: Path):
    with pytest.raises(MediaToolError) as failure:
        tools.extract_frame(VideoFile(RUN_4_DAMAGED, 0, 0), 10_000, tmp_path / "x.png", max_width=None)

    assert failure.value.code == "no_frame"


# ---------------------------------------------------------------- versions for the browser


def test_repackaging_keeps_the_timeline_and_starts_with_a_picture(tools: FFmpegTools, tmp_path: Path):
    output = tmp_path / "out.mp4"
    source = video_file(RECOVERED_MKV, tools.probe(RECOVERED_MKV))

    tools.make_preview(source, output, PreviewPlan(None, 1, False, None), **LIMITS)

    made = tools.probe(output)
    assert made.container == "mp4"
    assert made.video_codec == "h264"
    assert made.duration_ms == pytest.approx(11_478, abs=300)

    copy = video_file(output, made)
    start = tools.extract_frame(copy, 0, tmp_path / "start.png", max_width=None)
    assert start.at_ms == 0

    # The same moment shows the same picture in both.
    ours = tools.extract_frame(copy, 9000, tmp_path / "ours.png", max_width=None)
    theirs = tools.extract_frame(source, 9000, tmp_path / "theirs.png", max_width=None)
    assert ours.at_ms == pytest.approx(theirs.at_ms, abs=2)
    assert difference(ours.path, theirs.path) < 0.5


def test_converting_gives_a_picture_that_browsers_play(
    tools: FFmpegTools, edge_library: Path, tmp_path: Path
):
    path = edge_library / edge_cases.IN_HEVC
    output = tmp_path / "out.mp4"

    tools.make_preview(
        video_file(path, tools.probe(path)), output, PreviewPlan(720, 1, False, None), **LIMITS
    )

    made = tools.probe(output)
    # Never made larger than the original.
    assert (made.video_codec, made.width, made.height) == ("h264", 320, 180)
    assert made.streams[0]["pixel_format"] == "yuv420p"
    assert made.duration_ms == pytest.approx(8000, abs=200)


def test_a_version_that_grows_too_large_is_stopped(tools: FFmpegTools, tmp_path: Path):
    limits = {**LIMITS, "max_output_bytes": 50_000}

    with pytest.raises(MediaToolError) as failure:
        tools.make_preview(
            VideoFile(RUN_2, 0, 0), tmp_path / "out.mp4", PreviewPlan(720, 1, False, None), **limits
        )

    assert failure.value.code == "output_too_large"
    assert (tmp_path / "out.mp4").stat().st_size <= 50_000


@pytest.mark.parametrize("convert", [False, True])
def test_damage_is_left_out_and_the_rest_keeps_its_time(
    tools: FFmpegTools, edge_library: Path, tmp_path: Path, convert: bool
):
    path = edge_library / edge_cases.WITH_CHAPTERS
    source = video_file(path, tools.probe(path))
    output = tmp_path / "out.mp4"
    plan = PreviewPlan(720 if convert else None, 1, convert, None, left_out=((0, 1000), (5000, 7000)))

    tools.make_preview(source, output, plan, **LIMITS)

    made = tools.probe(output)
    copy = video_file(output, made)
    part = tools.decode(copy, 0, 12_000)
    assert made.duration_ms == pytest.approx(12_000, abs=200)
    assert not part.reported_errors
    assert not any(100 < frame.start_ms < 1000 or 5000 <= frame.start_ms < 7000 for frame in part.video)
    # A key picture every 2 s: an unchanged picture is back at 8 s at the latest.
    assert any(7000 <= frame.start_ms <= 8000 for frame in part.video)

    # The sound stays in step with the picture.
    assert part.audio[-1].start_ms == pytest.approx(12_000, abs=200)

    ours = tools.extract_frame(copy, 10_000, tmp_path / "ours.png", max_width=None)
    theirs = tools.extract_frame(source, 10_000, tmp_path / "theirs.png", max_width=None)
    assert ours.at_ms == pytest.approx(theirs.at_ms, abs=2)
    assert difference(ours.path, theirs.path) < 5


@pytest.mark.parametrize("convert", [False, True])
def test_hundreds_of_damaged_spots_can_be_left_out(
    tools: FFmpegTools, edge_library: Path, tmp_path: Path, convert: bool
):
    path = edge_library / edge_cases.WITH_CHAPTERS
    source = video_file(path, tools.probe(path))
    output = tmp_path / "out.mp4"
    # 10 of every 20 ms, from 4 s to 10 s.
    damage = tuple((start_ms, start_ms + 10) for start_ms in range(4005, 10_005, 20))
    plan = PreviewPlan(720 if convert else None, 1, convert, None, left_out=damage)
    assert len(damage) == 300

    tools.make_preview(source, output, plan, **LIMITS)

    originals = tools.decode(source, 0, 12_000).video
    kept = [
        frame.start_ms
        for frame in originals
        if not any(start_ms <= frame.start_ms < end_ms for start_ms, end_ms in damage)
    ]
    part = tools.decode(video_file(output, tools.probe(output)), 0, 12_000)
    shown = [frame.start_ms for frame in part.video]
    assert not part.reported_errors
    assert len(kept) < len(originals)

    if convert:
        assert shown == pytest.approx(kept, abs=2)
    else:
        # An unchanged picture waits for the next key picture, so more is missing.
        assert set(map(round, shown)) <= set(map(round, kept))
        assert shown[-1] == pytest.approx(kept[-1], abs=2)


@pytest.mark.parametrize("convert", [False, True])
def test_the_longest_list_of_damage_fits_in_one_command(
    tools: FFmpegTools, edge_library: Path, tmp_path: Path, convert: bool
):
    path = edge_library / edge_cases.WITH_CHAPTERS
    late_ms = 100 * 3600 * 1000
    damage = tuple((late_ms + 2000 * index, late_ms + 2000 * index + 1000) for index in range(MAX_LEFT_OUT))
    plan = PreviewPlan(720 if convert else None, 1, convert, None, left_out=damage)

    tools.make_preview(video_file(path, tools.probe(path)), tmp_path / "out.mp4", plan, **LIMITS)

    assert tools.probe(tmp_path / "out.mp4").duration_ms == pytest.approx(12_000, abs=200)
