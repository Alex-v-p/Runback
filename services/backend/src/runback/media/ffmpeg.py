"""`MediaTools` with the FFmpeg command line tools."""

import json
import re
import signal
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from PIL import Image

from runback.core.db import Json
from runback.media.contracts import (
    Chapter,
    DecodedFrame,
    DecodedPart,
    DurationSource,
    FrameImage,
    MediaToolError,
    PreviewPlan,
    ProbeResult,
    StopCheck,
    VideoFile,
)
from runback.media.process import KEPT_MESSAGE_BYTES, ToolRun, run_tool

# Local files only, in containers that hold their own footage. Playlists and lists of files
# (hls, dash, concat) are left out: they make FFmpeg open other files or addresses.
INPUT_LIMITS = (
    *("-protocol_whitelist", "file"),
    *("-format_whitelist", "mov,matroska,avi,mpegts,mpeg,flv,asf"),
)
# One thread: with more, the result of decoding damaged footage differs from run to run.
STRICT_DECODING = ("-threads", "1", "-err_detect", "explode")

CONTAINER_NAMES = {
    "mov,mp4,m4a,3gp,3g2,mj2": "mp4",
    "matroska,webm": "matroska",
}
HEADER_BYTES = 4096
EBML_MAGIC = b"\x1a\x45\xdf\xa3"

PROBE_TIMEOUT = 60.0
FRAME_TIMEOUT = 60.0
DECODE_BASE_TIMEOUT = 60.0
# Decoding slower than this many times the playing time counts as stuck.
DECODE_SLOWEST_FACTOR = 10

MAX_TEXT_BYTES = 64 * 1024**2
MAX_PICTURE_BYTES = 256 * 1024**2

# FFprobe stops at the first packet past the end. Sound and picture of one moment are not next to each
# other in a file, and pictures are not stored in the order they are shown, so it has to go on a little.
INTERLEAVING_MS = 2000
REORDERED_FRAMES = 16

ENCODER_THREADS = "4"

# Complaints of these are about the content of one frame: the container around it was read in full.
DECODER_MESSAGE = re.compile(
    r"\[(h264|hevc|av1|libdav1d|libaom-av1|vp8|vp9|libvpx|libvpx-vp9|mpeg4|mpeg2video|mjpeg"
    r"|aac|aac_latm|ac3|eac3|mp3|mp3float|opus|libopus|vorbis|flac) @ "
    r"|\s*Last message repeated "
)

# From the operating system, not from the content of the file. FFmpeg does not always pass such an error
# on, so silence here proves nothing: see `checking.py`.
UNREADABLE_SOURCE = re.compile(
    r"Input/output error|No such file or directory|Permission denied|Stale file handle|Host is down"
    r"|Transport endpoint is not connected|No such device|Connection timed out|Cannot send after"
)


class FFmpegTools:
    def __init__(self, scratch_dir: Path, check_stop: StopCheck | None = None) -> None:
        self._scratch_dir = scratch_dir
        self._check_stop = check_stop
        self._bytes_read = 0

    @property
    def bytes_read(self) -> int:
        return self._bytes_read

    def probe(self, path: Path) -> ProbeResult:
        entries = ("-show_program_version", "-show_format", "-show_streams", "-show_chapters")
        run = self._ffprobe([*entries, "-of", "json", *_input(path)], timeout=PROBE_TIMEOUT)

        # Ended by a signal or short of memory: the file was not judged.
        if run.exit_code < 0 or "Cannot allocate memory" in run.messages:
            raise MediaToolError(
                "source_unreadable", "The file could not be read. Its source may be offline."
            )

        if run.exit_code != 0:
            raise MediaToolError("not_a_video", "This file is not a video that the app can read.")

        return _probe_result(json.loads(run.output), container=_container_of(path))

    def decode(self, video: VideoFile, start_ms: int, end_ms: int) -> DecodedPart:
        first = _seconds(start_ms + video.start_offset_ms)
        reordering_ms = REORDERED_FRAMES * 1000 / video.frame_rate if video.frame_rate else 0
        last = _seconds(end_ms + INTERLEAVING_MS + reordering_ms + video.start_offset_ms)
        fields = (
            "packet=stream_index,codec_type,pts_time,pos,flags"
            ":frame=stream_index,media_type,pts_time,best_effort_timestamp_time,duration_time"
        )
        run = self._ffprobe(
            [
                *STRICT_DECODING,
                *("-read_intervals", f"{first}%{last}"),
                *("-show_entries", fields),
                *("-of", "compact"),
                *_input(video.path),
            ],
            timeout=DECODE_BASE_TIMEOUT + DECODE_SLOWEST_FACTOR * (end_ms - start_ms) / 1000,
        )

        return _decoded_part(run, video, start_ms, end_ms)

    def extract_frame(
        self, video: VideoFile, at_ms: float, output: Path, *, max_width: int | None, keyframe: bool = False
    ) -> FrameImage:
        picture = f"0:{video.video_stream}"
        one_frame = ("-frames:v", "1", "-fps_mode", "passthrough")
        scaling = () if max_width is None else ("-vf", f"scale=w='min({max_width},iw)':h=-2")
        run = self._ffmpeg(
            [
                # Without strict decoding, a damaged picture would be patched up with guesses.
                *STRICT_DECODING,
                *("-fflags", "+discardcorrupt"),
                *(["-noaccurate_seek"] if keyframe else []),
                *("-ss", _seconds(max(at_ms, 0))),
                "-copyts",
                *_input(video.path),
                *("-map", picture, *one_frame, *scaling),
                *("-c:v", "png", "-pix_fmt", "rgb24", "-f", "image2", "-update", "1", str(output)),
                # The same frame once more, tiny: this output states its time.
                *("-map", picture, *one_frame, "-vf", "scale=16:16"),
                # Without this the time would be rounded to the nominal frame rate.
                *("-enc_time_base", "1:90000", "-f", "framecrc", "pipe:1"),
            ],
            timeout=FRAME_TIMEOUT,
            max_output_bytes=MAX_PICTURE_BYTES,
        )
        shown_at_ms = _framecrc_time_ms(run.output)

        if shown_at_ms is None or not output.is_file():
            raise MediaToolError("no_frame", "There is no readable picture at this moment of the video.")

        with Image.open(output) as image:
            width, height = image.size

        return FrameImage(output, width, height, max(round(shown_at_ms - video.start_offset_ms), 0))

    def make_preview(
        self, video: VideoFile, output: Path, plan: PreviewPlan, *, timeout: float, max_output_bytes: int
    ) -> None:
        run = self._ffmpeg(
            [
                *("-threads", ENCODER_THREADS),
                *(() if plan.end_ms is None else ("-t", _seconds(plan.end_ms))),
                *_input(video.path),
                *("-map", f"0:{video.video_stream}", *_picture_options(plan)),
                *(() if plan.audio_stream is None else ("-map", f"0:{plan.audio_stream}")),
                *_sound_options(plan),
                *("-map_metadata", "-1", "-map_chapters", "-1", "-dn", "-sn"),
                *("-movflags", "+faststart", "-f", "mp4", str(output)),
            ],
            timeout=timeout,
            max_output_bytes=max_output_bytes,
        )

        if run.exit_code == -signal.SIGXFSZ or "File too large" in run.messages:
            raise MediaToolError(
                "output_too_large", "The version for the browser became much larger than expected."
            )

        if run.exit_code != 0 or not output.is_file():
            raise MediaToolError(
                "tool_failed", "A version for the browser could not be made from this video."
            )

    def _ffprobe(self, arguments: Sequence[str], *, timeout: float) -> ToolRun:
        command = ["ffprobe", "-hide_banner", "-v", "error", *arguments]

        return self._run(command, timeout=timeout, max_output_bytes=MAX_TEXT_BYTES)

    def _ffmpeg(self, arguments: Sequence[str], *, timeout: float, max_output_bytes: int) -> ToolRun:
        command = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", *arguments]

        return self._run(command, timeout=timeout, max_output_bytes=max_output_bytes)

    def _run(self, command: Sequence[str], *, timeout: float, max_output_bytes: int) -> ToolRun:
        run = run_tool(
            command,
            scratch_dir=self._scratch_dir,
            timeout=timeout,
            max_output_bytes=max_output_bytes,
            check_stop=self._check_stop,
        )
        self._bytes_read += run.bytes_read

        if "No space left on device" in run.messages:
            raise MediaToolError("no_space", "There is not enough free space for the app's own files.")

        # A share that goes away in the middle must never be mistaken for a damaged recording.
        if UNREADABLE_SOURCE.search(run.messages):
            raise MediaToolError(
                "source_unreadable", "The file could not be read. Its source may be offline."
            )

        return run


def _input(path: Path) -> tuple[str, ...]:
    # The explicit protocol: without it a name such as `concat:a` would be read as an instruction.
    return (*INPUT_LIMITS, "-i", f"file:{path}")


def _seconds(milliseconds: float) -> str:
    return f"{milliseconds / 1000:.6f}"


# ---------------------------------------------------------------- reading what FFprobe says


def _container_of(path: Path) -> str | None:
    """FFprobe gives Matroska and WebM one name; only the second plays in every browser."""
    with path.open("rb") as file:
        header = file.read(HEADER_BYTES)

    return "webm" if header.startswith(EBML_MAGIC) and b"webm" in header[:64] else None


def _probe_result(document: Json, *, container: str | None) -> ProbeResult:
    file_format = document.get("format", {})
    raw_streams = document.get("streams", [])
    picture = next((stream for stream in raw_streams if _is_picture(stream)), None)

    if picture is None:
        raise MediaToolError("no_video_stream", "This file has no video in it.")

    # Some sound codecs start a few milliseconds before zero, which players skip.
    start_offset_ms = max(_milliseconds(file_format.get("start_time")) or 0, 0)
    duration_ms, duration_source = _duration(picture, file_format, start_offset_ms)
    average_rate = _rate(picture.get("avg_frame_rate"))
    format_name = str(file_format.get("format_name", "unknown"))

    return ProbeResult(
        container=container or CONTAINER_NAMES.get(format_name, format_name.partition(",")[0]),
        duration_ms=duration_ms,
        duration_source=duration_source,
        file_duration_ms=_milliseconds(file_format.get("duration")),
        start_offset_ms=start_offset_ms,
        width=picture.get("width"),
        height=picture.get("height"),
        rotation=_rotation(picture),
        frame_rate=average_rate,
        variable_frame_rate=_has_variable_rate(average_rate, _rate(picture.get("r_frame_rate"))),
        video_codec=picture.get("codec_name", "unknown"),
        audio_track_count=sum(stream.get("codec_type") == "audio" for stream in raw_streams),
        streams=[_stream(stream) for stream in raw_streams],
        chapters=list(_chapters(document.get("chapters", []), start_offset_ms)),
        tags=_texts(file_format.get("tags", {})),
        tool_version=document.get("program_version", {}).get("version", "unknown"),
    )


def _is_picture(stream: Json) -> bool:
    is_cover = bool(stream.get("disposition", {}).get("attached_pic"))

    return stream.get("codec_type") == "video" and not is_cover


def _duration(
    picture: Json, file_format: Json, start_offset_ms: int
) -> tuple[int | None, DurationSource | None]:
    """The length of the timeline. Matroska files often state none for the picture itself."""
    own_duration_ms = _milliseconds(picture.get("duration"))

    if own_duration_ms:
        starts_at_ms = _milliseconds(picture.get("start_time")) or 0
        return own_duration_ms + max(starts_at_ms - start_offset_ms, 0), "video_stream"

    container_duration_ms = _milliseconds(file_format.get("duration"))

    return (container_duration_ms, "container") if container_duration_ms else (None, None)


def _stream(stream: Json) -> dict[str, Any]:
    tags = _texts(stream.get("tags", {}))

    return {
        "index": stream["index"],
        "kind": stream.get("codec_type", "unknown"),
        "codec": stream.get("codec_name", "unknown"),
        "profile": stream.get("profile"),
        "pixel_format": stream.get("pix_fmt"),
        "channels": stream.get("channels"),
        "language": None if tags.get("language") == "und" else tags.get("language"),
        "name": tags.get("title") or _handler_name(tags),
        "is_default": bool(stream.get("disposition", {}).get("default")),
        "is_cover": bool(stream.get("disposition", {}).get("attached_pic")),
    }


def _handler_name(tags: dict[str, str]) -> str | None:
    """MP4 has no field for a track name; some recorders use this one, which others fill with noise."""
    name = tags.get("handler_name", "")

    return None if name in ("", "SoundHandler", "VideoHandler", "SubtitleHandler") else name


def _chapters(chapters: Iterable[Json], start_offset_ms: int) -> Iterable[Chapter]:
    for chapter in chapters:
        start_ms = _milliseconds(chapter.get("start_time"))
        end_ms = _milliseconds(chapter.get("end_time"))

        if start_ms is None or end_ms is None:
            continue

        title = _texts(chapter.get("tags", {})).get("title")
        yield Chapter(max(start_ms - start_offset_ms, 0), max(end_ms - start_offset_ms, 0), title or None)


def _rotation(picture: Json) -> int:
    for side_data in picture.get("side_data_list", []):
        if "rotation" in side_data:
            # FFprobe counts counterclockwise.
            return -round(float(side_data["rotation"])) % 360

    return 0


def _rate(value: object) -> float | None:
    numerator, _, denominator = str(value).partition("/")

    try:
        return float(numerator) / float(denominator or 1) or None
    except (ValueError, ZeroDivisionError):
        return None


def _has_variable_rate(average: float | None, base: float | None) -> bool | None:
    """The base rate is the one that every frame time fits. Without gaps it equals the average."""
    if average is None or base is None:
        return None

    return abs(average - base) / base > 0.02


def _milliseconds(value: object) -> int | None:
    try:
        return round(float(str(value)) * 1000)
    except (ValueError, OverflowError):
        return None


def _texts(tags: Json) -> dict[str, str]:
    # PostgreSQL text and JSON cannot hold a NUL.
    return {str(key).lower(): str(value).replace("\0", "") for key, value in tags.items()}


def _decoded_part(run: ToolRun, video: VideoFile, start_ms: int, end_ms: int) -> DecodedPart:
    pictures: list[DecodedFrame] = []
    sound: list[DecodedFrame] = []
    picture_times: list[float] = []
    positions: list[int] = []
    held: DecodedFrame | None = None
    audio_stream = None if video.audio_stream is None else str(video.audio_stream)
    # A long list of messages was cut off, and the rest could be about the container.
    was_cut_off = len(run.messages.encode()) >= KEPT_MESSAGE_BYTES
    knows_all_pictures = not was_cut_off and all(
        DECODER_MESSAGE.match(message) for message in run.messages.splitlines() if message.strip()
    )

    for line in run.output.splitlines():
        section, *fields = line.split("|")
        values = dict(field.partition("=")[::2] for field in fields)
        media_type = values.get("media_type") or values.get("codec_type")
        stream = values.get("stream_index")
        frame = _decoded_frame(values, video.start_offset_ms)
        is_picture = media_type == "video" and stream == str(video.video_stream)

        if section == "packet":
            if values.get("pos", "").isdigit():
                positions.append(int(values["pos"]))

            # "D": not meant to be shown.
            if not is_picture or "D" in values.get("flags", ""):
                continue

            if frame is None:
                knows_all_pictures = False
            elif start_ms <= frame.start_ms < end_ms:
                picture_times.append(frame.start_ms)

            continue

        if frame is None:
            continue

        if is_picture and frame.start_ms < start_ms:
            held = frame if held is None or frame.start_ms > held.start_ms else held

        if not start_ms <= frame.start_ms < end_ms:
            continue

        if is_picture:
            pictures.append(frame)
        elif media_type == "audio":
            audio_stream = audio_stream or stream

            if stream == audio_stream:
                sound.append(frame)

    return DecodedPart(
        video=_in_order(pictures),
        audio=_in_order(sound),
        reported_errors=run.exit_code != 0 or bool(run.messages.strip()),
        held=held,
        picture_times=tuple(sorted(picture_times)),
        knows_all_pictures=knows_all_pictures and run.exit_code == 0,
        byte_range=(min(positions), max(positions)) if positions else None,
    )


def _decoded_frame(values: dict[str, str], start_offset_ms: int) -> DecodedFrame | None:
    try:
        start = float(values.get("pts_time", ""))
    except ValueError:
        try:
            start = float(values.get("best_effort_timestamp_time", ""))
        except ValueError:
            return None

    try:
        duration = float(values.get("duration_time", ""))
    except ValueError:
        duration = 0.0

    return DecodedFrame(start * 1000 - start_offset_ms, duration * 1000 or None)


def _in_order(frames: Iterable[DecodedFrame]) -> tuple[DecodedFrame, ...]:
    return tuple(sorted(frames, key=lambda frame: frame.start_ms))


def _framecrc_time_ms(output: str) -> float | None:
    """Reads `#tb 0: 1/15` and then `0, <dts>, <pts>, …`."""
    time_base = 0.0

    for line in output.splitlines():
        if line.startswith("#tb 0:"):
            time_base = _rate(line.partition(":")[2].strip()) or 0.0
        elif not line.startswith("#") and time_base:
            return int(line.split(",")[2]) * time_base * 1000

    return None


# ---------------------------------------------------------------- options for a preview


def _picture_options(plan: PreviewPlan) -> tuple[str, ...]:
    # The first picture may come later than the first sound. It is shown from the very start, so that
    # position 0 is not black; all other times stay as they are.
    first_from_zero = r"setts=pts=if(eq(N\,0)\,0\,PTS):dts=if(eq(N\,0)\,DTS-PTS\,DTS)"

    if plan.convert_to_height is None:
        leave_out = f"{_drop_damaged_pictures(plan)}," if plan.left_out else ""

        return ("-c:v", "copy", "-bsf:v", f"{leave_out}{first_from_zero}")

    height = plan.convert_to_height
    leave_out = f"select='not({_is_left_out(plan, 't')})'," if plan.left_out else ""

    return (
        *("-vf", f"{leave_out}scale=w=-2:h='trunc(min({height},ih)/2)*2'"),
        *("-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"),
        *("-maxrate", "5M", "-bufsize", "10M", "-threads", ENCODER_THREADS, "-fps_mode", "vfr"),
        *("-bsf:v", first_from_zero),
        # By default FFmpeg gives up when most of a video is damaged.
        *("-max_error_rate:v", "1"),
    )


def _sound_options(plan: PreviewPlan) -> tuple[str, ...]:
    if not plan.convert_audio:
        leave_out = f"noise=drop='{_is_left_out(plan, 'pts*tb')}'"

        return ("-c:a", "copy", *(("-bsf:a", leave_out) if plan.left_out else ()))

    # The encoder would close a gap and shift all later sound, so the gap is filled with silence.
    silence = f"volume=volume=0:enable='{_is_left_out(plan, 't')}',aresample=async=1"

    return (
        *("-c:a", "aac", "-b:a", "160k", "-max_error_rate:a", "1"),
        *(("-af", silence) if plan.left_out else ()),
    )


def _is_left_out(plan: PreviewPlan, time: str) -> str:
    """An FFmpeg expression that is 1 inside the damaged ranges. `time` gives the time in seconds.

    It halves the list of borders at every step: FFmpeg refuses a sum of about a hundred ranges, because
    each term is nested in the next one.
    """
    borders = [f"{border_ms / 1000:.3f}" for damage in plan.left_out for border_ms in damage]

    def search(fewest: int, most: int) -> str:
        """`fewest` and `most`: how many borders can lie before this time. Inside damage it is odd."""
        if fewest == most:
            return str(fewest % 2)

        middle = (fewest + most) // 2

        return f"if(lt({time},{borders[middle]}),{search(fewest, middle)},{search(middle + 1, most)})"

    return search(0, len(borders))


def _drop_damaged_pictures(plan: PreviewPlan) -> str:
    """Drops the damaged ranges and what follows until the next picture that needs no other one.

    Register 0 says whether pictures are being dropped, register 1 when they came back. A few pictures
    stored after that one are shown before it, and need pictures that were dropped.
    """
    is_dropping = f"st(0,if({_is_left_out(plan, 'pts*tb')},1,if(key,0*if(ld(0),st(1,pts)),ld(0))))"

    return f"noise=drop='{is_dropping};ld(0)+gt(ld(1),0)*lt(pts,ld(1))'"
