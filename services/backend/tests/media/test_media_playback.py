import pytest

from runback.media.playback import Stream, choose_version, default_audio_track, estimate_size


def video(codec: str = "h264", pixel_format: str = "yuv420p") -> Stream:
    return Stream(index=0, kind="video", codec=codec, pixel_format=pixel_format)


def audio(index: int, codec: str = "aac", *, is_default: bool = False) -> Stream:
    return Stream(index=index, kind="audio", codec=codec, is_default=is_default)


@pytest.mark.parametrize(
    ("container", "streams", "expected"),
    [
        ("mp4", [video(), audio(1)], (True, "unchanged", "unchanged")),
        ("mp4", [video()], (True, "unchanged", "unchanged")),
        ("webm", [video("vp9"), audio(1, "opus")], (True, "unchanged", "unchanged")),
        ("matroska", [video(), audio(1)], (False, "unchanged", "unchanged")),
        ("matroska", [video(), audio(1, "opus")], (False, "unchanged", "converted")),
        ("mp4", [video(), audio(1, "ac3")], (False, "unchanged", "converted")),
        ("mp4", [video("hevc"), audio(1)], (False, "converted", "unchanged")),
        ("mp4", [video("h264", "yuv420p10le"), audio(1)], (False, "converted", "unchanged")),
        ("avi", [video("mpeg4"), audio(1, "mp3")], (False, "converted", "unchanged")),
    ],
)
def test_the_least_invasive_version_is_chosen(container: str, streams: list[Stream], expected: tuple):
    version = choose_version(container, streams, default_audio_track(streams))

    assert (version.is_original, version.picture, version.sound) == expected


def test_another_sound_track_needs_a_version_with_the_same_picture():
    streams = [video(), audio(1), audio(2, is_default=True)]

    assert default_audio_track(streams) == 2
    assert choose_version("mp4", streams, 2).is_original

    other = choose_version("mp4", streams, 1)
    assert not other.is_original
    assert other.picture == "unchanged"
    assert other.audio_track == 1


def test_the_picture_is_converted_when_the_browser_failed_to_play_it():
    version = choose_version("mp4", [video(), audio(1)], 1, convert_picture=True)

    assert not version.is_original
    assert version.picture == "converted"


def test_the_size_of_converted_sound_is_counted():
    version = choose_version("mp4", [video(), audio(1, codec="ac3")], 1)

    assert (version.picture, version.sound) == ("unchanged", "converted")
    assert estimate_size(version, original_bytes=1000, duration_ms=10_000) == 1000 + 200_000
    assert estimate_size(version, original_bytes=1000, duration_ms=None) is None
