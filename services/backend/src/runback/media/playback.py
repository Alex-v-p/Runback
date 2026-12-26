"""How a browser can play a video: the original, a repackaged copy, or a converted one.

Browsers differ, so this is the cautious choice for all of them. The original always stays available:
the player may try it first and ask for another version when that fails.
"""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

PREVIEW_VERSION = "v1"
CONVERTED_HEIGHT = 720

# Rough sizes, to warn before a large file is made.
CONVERTED_VIDEO_BYTES_PER_SECOND = 3_000_000 // 8
CONVERTED_AUDIO_BYTES_PER_SECOND = 160_000 // 8

PLAYABLE_PICTURES = {
    "mp4": frozenset({"h264", "av1", "vp9"}),
    "webm": frozenset({"vp8", "vp9", "av1"}),
}
PLAYABLE_SOUND = {
    "mp4": frozenset({"aac", "mp3", "opus", "flac"}),
    "webm": frozenset({"opus", "vorbis"}),
}
# Other H.264 variants (10 bits, 4:4:4) are not played by browsers.
PLAYABLE_PIXEL_FORMATS = frozenset({"yuv420p", "yuvj420p", None})


class Stream(BaseModel):
    """One track, as stored in `media_probe.streams`."""

    index: int
    kind: str
    codec: str
    profile: str | None = None
    pixel_format: str | None = None
    channels: int | None = None
    language: str | None = None
    name: str | None = None
    is_default: bool = False
    is_cover: bool = False


Handling = Literal["unchanged", "converted"]


@dataclass(frozen=True)
class Version:
    """What the browser gets for one sound track. `is_original`: the recording itself."""

    audio_track: int | None
    picture: Handling
    sound: Handling
    is_original: bool

    @property
    def config_key(self) -> str:
        picture = "copy" if self.picture == "unchanged" else f"h{CONVERTED_HEIGHT}"
        sound = "none" if self.audio_track is None else f"a{self.audio_track}"

        return f"{PREVIEW_VERSION}-{picture}-{sound}"


def picture_stream(streams: list[Stream]) -> Stream | None:
    return next((stream for stream in streams if stream.kind == "video" and not stream.is_cover), None)


def audio_streams(streams: list[Stream]) -> list[Stream]:
    return [stream for stream in streams if stream.kind == "audio"]


def default_audio_track(streams: list[Stream]) -> int | None:
    """The one a browser plays by itself. Like all track numbers here, its index in the file."""
    tracks = audio_streams(streams)

    return next((track.index for track in tracks if track.is_default), tracks[0].index if tracks else None)


def choose_version(
    container: str, streams: list[Stream], audio_track: int | None, *, convert_picture: bool = False
) -> Version:
    """The least invasive version. `convert_picture`: the browser could not play that one."""
    picture = picture_stream(streams)
    sound = next((stream for stream in audio_streams(streams) if stream.index == audio_track), None)

    is_original = (
        not convert_picture
        and audio_track == default_audio_track(streams)
        and _plays(picture, PLAYABLE_PICTURES.get(container))
        and (sound is None or _plays(sound, PLAYABLE_SOUND.get(container)))
    )
    # Every version that the app makes is an MP4.
    keeps_picture = is_original or (not convert_picture and _plays(picture, PLAYABLE_PICTURES["mp4"]))
    keeps_sound = is_original or sound is None or sound.codec in ("aac", "mp3")

    return Version(
        audio_track=audio_track,
        picture="unchanged" if keeps_picture else "converted",
        sound="unchanged" if keeps_sound else "converted",
        is_original=is_original,
    )


def estimate_size(version: Version, *, original_bytes: int, duration_ms: int | None) -> int | None:
    """None when the length is unknown and something has to be converted."""
    if version.picture == "unchanged" and version.sound == "unchanged":
        return original_bytes

    if duration_ms is None:
        return None

    sound_bytes = duration_ms * CONVERTED_AUDIO_BYTES_PER_SECOND // 1000

    if version.picture == "unchanged":
        return original_bytes + sound_bytes

    return duration_ms * CONVERTED_VIDEO_BYTES_PER_SECOND // 1000 + sound_bytes


def _plays(stream: Stream | None, codecs: frozenset[str] | None) -> bool:
    if stream is None or codecs is None or stream.codec not in codecs:
        return False

    return stream.codec != "h264" or stream.pixel_format in PLAYABLE_PIXEL_FORMATS
