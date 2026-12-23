"""The videos of the edge-case library: everything that the bundled fixtures do not have.

FFmpeg draws them from test patterns, so they are synthetic and need no download. Some are damaged or
are no video at all, on purpose. The games do not exist.
"""

import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

SIZE = "320x180"
RATE = 15

CHAPTERS = """;FFMETADATA1
[CHAPTER]
TIMEBASE=1/1000
START=0
END=4000
title=Harbour
[CHAPTER]
TIMEBASE=1/1000
START=4000
END=9000
title=The lighthouse
[CHAPTER]
TIMEBASE=1/1000
START=9000
END=12000
title=Storm
"""

# FFmpeg would open the files and addresses in here, if it were allowed to.
PLAYLIST = """#EXTM3U
#EXT-X-TARGETDURATION:10
#EXTINF:10,
file:///etc/hostname
#EXTINF:10,
http://127.0.0.1:9/never-requested.ts
#EXT-X-ENDLIST
"""

WEB_PAGE = "<!doctype html><title>Not a video</title><script>document.title = 'ran'</script>\n"

LONG_RECORDING_SECONDS = 2 * 60 * 60


@dataclass(frozen=True)
class Clip:
    """`hue` turns the colours of the test pattern, so that clips can be told apart."""

    path: str
    seconds: int
    hue: int
    # One tone per sound track, in Hz.
    tones: tuple[int, ...] = (440,)
    video_options: tuple[str, ...] = ()
    audio_options: tuple[str, ...] = ()
    picture_filter: str = ""
    size: str = SIZE
    rate: int = RATE
    chapters: bool = False


H264 = ("-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p", "-g", "30")
HEVC = (
    *("-c:v", "libx265", "-preset", "ultrafast", "-crf", "32", "-pix_fmt", "yuv420p", "-tag:v", "hvc1"),
    *("-x265-params", "log-level=error:pools=1:frame-threads=1"),
)
AAC = ("-c:a", "aac", "-b:a", "48k")

EMBER_A = "Recordings/2024/Ember Keep/Run A"
EMBER_A_NEXT_YEAR = "Recordings/2025/Ember Keep/Run A"
TIDAL = "Recordings/2025/Tidal Drift"
HOLLOW = "Recordings-Archive/2022/Hollow Circuit"
HOLLOW_LATER = "Recordings-Archive/2023/Hollow Circuit"
TIDAL_ARCHIVE = "Recordings-Archive/2023/Tidal Drift"

DAMAGED_TAIL = f"{EMBER_A}/Session 2.mp4"
TWO_SOUND_TRACKS = f"{EMBER_A_NEXT_YEAR}/Session 3 2025-01-11 20-15-00.mp4"
WITH_CHAPTERS = f"{EMBER_A}/Session 1.mp4"
WITH_CHAPTERS_MATROSKA = f"{HOLLOW_LATER}/Part 1.mkv"
IN_HEVC = f"{TIDAL}/Tidal Drift 2025-03-02 19-30-00.mp4"
VARIABLE_FRAME_RATE = f"{TIDAL}/Tidal Drift 2025-03-09 21-05-00.mp4"
LONG_RECORDING = f"{HOLLOW}/Long night 2022-11-05.mp4"
INTERRUPTED_RECORDING = f"{TIDAL_ARCHIVE}/Interrupted.mkv"
DISGUISED_PLAYLIST = f"{TIDAL_ARCHIVE}/Playlist.mp4"
DISGUISED_WEB_PAGE = f"{TIDAL_ARCHIVE}/Web page.mp4"
EMPTY_FILE = f"{TIDAL_ARCHIVE}/Empty.mp4"

CLIPS = (
    Clip(WITH_CHAPTERS, 12, hue=0, chapters=True, video_options=H264, audio_options=AAC),
    Clip(DAMAGED_TAIL, 12, hue=20, video_options=(*H264, "-movflags", "+faststart"), audio_options=AAC),
    Clip(
        TWO_SOUND_TRACKS,
        10,
        hue=40,
        tones=(330, 880),
        video_options=H264,
        audio_options=(
            *AAC,
            *("-metadata:s:a:0", "handler_name=Game", "-metadata:s:a:0", "language=eng"),
            *("-metadata:s:a:1", "handler_name=Voice chat", "-metadata:s:a:1", "language=nld"),
            *("-disposition:a:0", "default", "-disposition:a:1", "0"),
        ),
    ),
    Clip(IN_HEVC, 8, hue=120, video_options=HEVC, audio_options=AAC),
    Clip(
        VARIABLE_FRAME_RATE,
        10,
        hue=140,
        # Holds one picture for a while, as a recorder does on a still screen.
        picture_filter="select='not(between(mod(t,4),1,2.5))'",
        video_options=(*H264, "-fps_mode", "vfr"),
        audio_options=AAC,
    ),
    Clip(
        LONG_RECORDING,
        LONG_RECORDING_SECONDS,
        hue=220,
        size="160x90",
        rate=1,
        video_options=(*H264, "-tune", "stillimage"),
        audio_options=("-c:a", "aac", "-b:a", "8k", "-ar", "8000"),
    ),
    Clip(
        WITH_CHAPTERS_MATROSKA,
        12,
        hue=240,
        chapters=True,
        video_options=H264,
        audio_options=("-c:a", "libopus", "-b:a", "32k"),
    ),
    Clip(INTERRUPTED_RECORDING, 12, hue=160, video_options=H264, audio_options=AAC),
)

# Share of the file that is kept.
CUT_OFF = {DAMAGED_TAIL: 0.7, INTERRUPTED_RECORDING: 0.6}

NOT_VIDEOS = {DISGUISED_PLAYLIST: PLAYLIST, DISGUISED_WEB_PAGE: WEB_PAGE, EMPTY_FILE: ""}


class EdgeCaseError(Exception):
    pass


def build_edge_case_videos(library: Path) -> None:
    """Writes the videos below `library`, in the two roots `Recordings` and `Recordings-Archive`."""
    for clip in CLIPS:
        make_clip(clip, library)

    for path, share in CUT_OFF.items():
        cut_off(library / path, share)

    for path, text in NOT_VIDEOS.items():
        target = library / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def make_clip(clip: Clip, library: Path) -> Path:
    output = library / clip.path
    output.parent.mkdir(parents=True, exist_ok=True)

    pattern = f"testsrc2=size={clip.size}:rate={clip.rate}:duration={clip.seconds}"
    picture = ",".join(part for part in (f"hue=h={clip.hue}", clip.picture_filter) if part)
    inputs = ["-f", "lavfi", "-i", pattern]
    maps = ["-map", "0:v"]

    for number, tone in enumerate(clip.tones, start=1):
        inputs += ["-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration={clip.seconds}"]
        maps += ["-map", f"{number}:a"]

    with tempfile.TemporaryDirectory() as folder:
        if clip.chapters:
            chapters_file = Path(folder) / "chapters.txt"
            chapters_file.write_text(CHAPTERS, encoding="utf-8")
            chapters_input = len(clip.tones) + 1
            inputs += ["-f", "ffmetadata", "-i", str(chapters_file)]
            maps += ["-map_chapters", str(chapters_input)]

        # One thread and no version numbers: the same FFmpeg writes the same bytes again.
        run_ffmpeg(
            [
                *inputs,
                *maps,
                *("-vf", picture, "-threads", "1"),
                *clip.video_options,
                *clip.audio_options,
                *("-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact"),
                str(output),
            ]
        )

    return output


def cut_off(video: Path, share: float) -> None:
    """Leaves only the first part, as when a recorder or a copy stops halfway."""
    kept = video.read_bytes()[: int(video.stat().st_size * share)]
    video.write_bytes(kept)


def run_ffmpeg(arguments: Sequence[str]) -> None:
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", *arguments]
    result = subprocess.run(command, capture_output=True, text=True, check=False)

    if result.returncode != 0:
        raise EdgeCaseError(f"FFmpeg failed: {result.stderr.strip()[-500:]}")
