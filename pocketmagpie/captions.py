import json
import re
import tempfile
from collections.abc import Callable
from itertools import accumulate
from pathlib import Path
from typing import NamedTuple, Protocol

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.assemble import Clip, load_revision
from pocketmagpie.outings import Outing, outing_folder
from pocketmagpie.scan import File, library, original
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    config,
    fingerprint,
    tilde,
)
from pocketmagpie.tools import run_tool

DEFAULT_MODEL = Path("~/.pocketmagpie/models/whisper/ggml-large-v3-turbo-q5_0.bin")
DEFAULT_TRANSCRIBER = "ffmpeg_whisper"
AUTO_LANGUAGE = "auto"
LANGUAGE_PATTERN = r"^(auto|[a-z]{2,3})$"
WHISPER_FILTER = "whisper"
FETCH_COMMAND = "pmag models fetch whisper"
SECONDS_PER_MILLISECOND = 1e-3
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 10
NOISE_MARKS = re.compile(r"^[\[(].*[\])]$")


class Segment(State):
    start: Seconds = Field(ge=0)
    end: Seconds = Field(ge=0)
    text: str


class Transcript(State):
    segments: list[Segment]


class Caption(State):
    start: Seconds
    end: Seconds
    text: str
    clip: int


class Captions(State):
    timing: str
    language: str
    model: str
    captions: list[Caption]


class Transcriber(Protocol):
    def transcribe(
        self, audio_source: Path, start: Seconds, end: Seconds, language: str | None
    ) -> list[Segment]:
        """Words heard from `start` to `end` in the file's own time. The segments'
        times count from `start`. `None` as the language means that it is detected."""
        ...


type Runner = Callable[..., bytes]


def readable_path(path: Path) -> str:
    return tilde(path) if path.is_relative_to(Path.home()) else str(path)


class FfmpegWhisper:
    def __init__(self, model: Path, run: Runner = run_tool) -> None:
        self.model = model
        self.run = run

    def transcribe(
        self, audio_source: Path, start: Seconds, end: Seconds, language: str | None
    ) -> list[Segment]:
        self.check_ready()
        if not self.run(
            *("ffprobe", "-select_streams", "a:0", "-show_entries", "stream=index"),
            *("-of", "csv=p=0", audio_source),
        ).strip():
            return []
        length = end - start
        with tempfile.TemporaryDirectory(prefix="captions-") as folder:
            destination = Path(folder, "segments.jsonl")
            self.run(
                *("ffmpeg", "-ss", f"{start:.6f}", "-t", f"{length:.6f}"),
                *("-i", audio_source, "-map", "0:a:0"),
                *("-af", self.filter(language, destination), "-f", "null"),
                timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * length,
            )
            lines = destination.read_text() if destination.exists() else ""
        return parse_segments(lines)

    def filter(self, language: str | None, destination: Path) -> str:
        options = {
            "model": colour.quote(self.model),
            "language": language or AUTO_LANGUAGE,
            "destination": colour.quote(destination),
            "format": "json",
        }
        return WHISPER_FILTER + "=" + ":".join(f"{k}={v}" for k, v in options.items())

    def check_ready(self) -> None:
        filters = self.run("ffmpeg", "-hide_banner", "-filters").decode()
        if f" {WHISPER_FILTER} " not in filters:
            raise UserError(
                "This ffmpeg has no whisper filter, so speech can't be turned into "
                "text. Fix: brew install ffmpeg-full (ffmpeg 8 or later), or run: "
                "just setup"
            )
        if not self.model.is_file():
            raise UserError(
                f"The speech model is missing: {readable_path(self.model)}. Fix: put "
                f"{DEFAULT_MODEL.name} there, or run: {FETCH_COMMAND}"
            )


def parse_segments(lines: str) -> list[Segment]:
    found = []
    for line in lines.splitlines():
        if not line.strip():
            continue
        try:
            each = json.loads(line)
            text = str(each["text"]).strip()
            start = float(each["start"]) * SECONDS_PER_MILLISECOND
            end = float(each["end"]) * SECONDS_PER_MILLISECOND
        except (ValueError, KeyError, TypeError):
            raise UserError(
                "ffmpeg's speech text could not be read. Fix: update ffmpeg with: "
                "brew upgrade ffmpeg-full"
            ) from None
        if text and not NOISE_MARKS.match(text):
            found.append(Segment(start=max(0, start), end=max(0, end), text=text))
    return found


TRANSCRIBERS: dict[str, Callable[[Path], Transcriber]] = {
    DEFAULT_TRANSCRIBER: FfmpegWhisper
}


def chosen_transcriber() -> tuple[Transcriber, Path]:
    name = config().captions_transcriber
    if name not in TRANSCRIBERS:
        raise UserError(
            f"There is no transcriber {name}. Choose from: {', '.join(TRANSCRIBERS)}"
        )
    model = (config().whisper_model or DEFAULT_MODEL).expanduser()
    return TRANSCRIBERS[name](model), model


def _cache_name(file: File, model: Path, language: str) -> str:
    stem = re.sub(r"[^a-zA-Z0-9._-]", "_", model.stem)
    return f"{file.id}-{stem}-{language}.json"


def _cache_path(folder: Folder, file: File, model: Path, language: str) -> Path:
    return folder.state / "cache/captions" / _cache_name(file, model, language)


def _timing(clips: list[Clip]) -> str:
    return fingerprint([[c.slot, c.file, c.in_, c.out, c.speed] for c in clips])


def captions_path(folder: Folder, outing: Outing) -> Path:
    return outing_folder(folder, outing) / "captions.json"


def stored(folder: Folder, outing: Outing) -> Captions | None:
    """The saved captions, unless the cut's clips, their times or speeds changed."""
    path = captions_path(folder, outing)
    if not path.exists():
        return None
    found = Captions.load(path)
    return (
        found if found.timing == _timing(load_revision(folder, outing).clips) else None
    )


def files_of(folder: Folder, clips: list[Clip]) -> dict[str, File]:
    known = {file.id: file for file in library(folder).files}
    missing = [clip.file for clip in clips if clip.file not in known]
    if missing:
        raise UserError(
            f"The cut uses {missing[0]}, which is not in the folder. Fix: pmag scan"
        )
    return {id: known[id] for id in dict.fromkeys(clip.file for clip in clips)}


def to_reel(clips: list[Clip], heard: dict[str, list[Segment]]) -> list[Caption]:
    starts = accumulate((clip.length for clip in clips), initial=0.0)
    found = []
    for clip, reel_start in zip(clips, starts, strict=False):
        for segment in heard.get(clip.file, []):
            first, last = max(segment.start, clip.in_), min(segment.end, clip.out)
            if last <= first:
                continue
            found.append(
                Caption(
                    start=round(reel_start + (first - clip.in_) / clip.speed, 3),
                    end=round(reel_start + (last - clip.in_) / clip.speed, 3),
                    text=segment.text,
                    clip=clip.slot,
                )
            )
    return sorted(found, key=lambda each: (each.start, each.end))


class Heard(NamedTuple):
    segments: dict[str, list[Segment]]
    transcribed: int


def hear(
    folder: Folder,
    files: dict[str, File],
    language: str,
    transcriber: Transcriber,
    model: Path,
) -> Heard:
    heard: dict[str, list[Segment]] = {}
    transcribed = 0
    for id, file in files.items():
        assert file.video
        path = _cache_path(folder, file, model, language)
        if path.exists():
            heard[id] = Transcript.load(path).segments
            continue
        start = file.video.start
        end = start + file.video.duration
        found = transcriber.transcribe(
            original(folder, file),
            start,
            end,
            None if language == AUTO_LANGUAGE else language,
        )
        Transcript(segments=found).save(path)
        heard[id] = found
        transcribed += 1
    return Heard(heard, transcribed)


class Result(NamedTuple):
    captions: Captions
    transcribed: int
    reused: bool


def pending(folder: Folder, outing: Outing, language: str, model: Path) -> list[str]:
    clips = load_revision(folder, outing).clips
    files = files_of(folder, clips)
    return [
        file.clip or id
        for id, file in files.items()
        if not _cache_path(folder, file, model, language).exists()
    ]


def make_captions(
    folder: Folder,
    outing: Outing,
    language: str | None = None,
    transcriber: Transcriber | None = None,
    model: Path | None = None,
) -> Result:
    language = language or config().captions_language
    if not re.fullmatch(LANGUAGE_PATTERN, language):
        raise UserError(f"{language} is not a language code. Fix: use auto, en, de, …")
    if transcriber is None or model is None:
        transcriber, model = chosen_transcriber()
    cut = load_revision(folder, outing)
    done = stored(folder, outing)
    if done and (done.language, done.model) == (language, model.stem):
        return Result(done, 0, reused=True)
    files = files_of(folder, cut.clips)
    for file in files.values():
        if not file.video:
            raise UserError(f"{file.path} is not a video. Fix: pmag scan")
    heard = hear(folder, files, language, transcriber, model)
    found = Captions(
        timing=_timing(cut.clips),
        language=language,
        model=model.stem,
        captions=to_reel(cut.clips, heard.segments),
    )
    found.save(captions_path(folder, outing))
    return Result(found, heard.transcribed, reused=False)
