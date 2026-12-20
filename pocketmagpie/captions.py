import hashlib
import json
import re
import shutil
import tempfile
import urllib.request
from collections.abc import Callable
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple, Protocol

from pydantic import Field

from pocketmagpie import colour, timing
from pocketmagpie.assemble import Clip, load_revision, reel_starts
from pocketmagpie.project import project_folder
from pocketmagpie.scan import File, Video, library, original
from pocketmagpie.state import (
    AUTO_LANGUAGE,
    DEFAULT_TRANSCRIBER,
    LANGUAGE_PATTERN,
    Config,
    Folder,
    Seconds,
    State,
    UserError,
    config,
    fingerprint,
    refuse_links,
    tilde,
)
from pocketmagpie.timing import Speed
from pocketmagpie.tools import ffmpeg_filters, run_tool

DEFAULT_MODEL = Path("~/.pocketmagpie/models/whisper/ggml-large-v3-turbo-q5_0.bin")
WHISPER_URL = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/"
    "5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin"
)
WHISPER_SHA256 = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"
DOWNLOAD_TIMEOUT_SECONDS = 60
WHISPER_FILTER = "whisper"
FETCH_COMMAND = "pmag models fetch whisper"
SECONDS_PER_MILLISECOND = 1e-3
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 10
NOISE_MARKS = re.compile(r"^[\[(][^\])]*[\])]$")
LOOSE_LINE = re.compile(
    r'"start":\s*(?P<start>\d+).*?"end":\s*(?P<end>\d+).*?"text":\s*"(?P<text>.*?)"'
    r'\s*(?:,\s*"language".*?)?\}\s*$'
)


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
    source: str
    captions: list[Caption]


class Transcriber(Protocol):
    name: str
    model: Path

    def check_ready(self) -> None: ...

    def transcribe(
        self,
        audio_source: Path,
        start: Seconds,
        end: Seconds,
        language: str | None,
        scratch: Path,
    ) -> list[Segment]: ...


class FfmpegWhisper:
    name = DEFAULT_TRANSCRIBER

    def __init__(
        self,
        model: Path,
        queue: Seconds | None = None,
        run: Callable[..., bytes] = run_tool,
        filters: Callable[[], str] = ffmpeg_filters,
    ) -> None:
        self.model = model
        self.queue = queue
        self.run = run
        self.filters = filters

    def transcribe(
        self,
        audio_source: Path,
        start: Seconds,
        end: Seconds,
        language: str | None,
        scratch: Path,
    ) -> list[Segment]:
        if not self.run(
            *("ffprobe", "-select_streams", "a:0", "-show_entries", "stream=index"),
            *("-of", "csv=p=0", audio_source),
        ).strip():
            return []
        length = end - start
        destination = scratch / "segments.jsonl"
        self.run(
            *("ffmpeg", "-ss", f"{start:.6f}", "-t", f"{length:.6f}"),
            *("-i", audio_source, "-map", "0:a:0"),
            *("-af", self.filter(language, destination), "-f", "null"),
            timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * length,
        )
        if not destination.exists():
            raise UserError(
                "ffmpeg wrote no speech text. Fix: update ffmpeg with: "
                "brew upgrade ffmpeg-full"
            )
        return parse_segments(destination.read_text())

    def filter(self, language: str | None, destination: Path) -> str:
        options = {
            "model": colour.quote(self.model),
            "language": language or AUTO_LANGUAGE,
            "destination": colour.quote(destination),
            "format": "json",
        }
        if self.queue is not None:
            options["queue"] = f"{self.queue:g}"
        return WHISPER_FILTER + "=" + ":".join(f"{k}={v}" for k, v in options.items())

    def check_ready(self) -> None:
        if f" {WHISPER_FILTER} " not in self.filters():
            raise UserError(
                "This ffmpeg has no whisper filter, so speech can't be turned into "
                "text. Fix: brew install ffmpeg-full (ffmpeg 8 or later), or run: "
                "just setup"
            )
        if not self.model.is_file():
            raise UserError(
                f"The speech model is missing: {tilde(self.model)}. Fix: put "
                f"{DEFAULT_MODEL.name} there, or run: {FETCH_COMMAND}"
            )


def parse_segments(lines: str) -> list[Segment]:
    found = []
    for line in lines.splitlines():
        heard = _read_line(line)
        if heard:
            start, end, text = heard
            text = text.strip()
            if text and not NOISE_MARKS.match(text):
                found.append(Segment(start=start, end=end, text=text))
    return found


def _read_line(line: str) -> tuple[Seconds, Seconds, str] | None:
    try:
        each = json.loads(line)
        start, end, text = each["start"], each["end"], str(each["text"])
    except (ValueError, KeyError, TypeError):
        # af_whisper may not escape the quotes in a text, which breaks the JSON.
        loose = LOOSE_LINE.search(line)
        if not loose:
            return None
        start, end, text = loose["start"], loose["end"], loose["text"]
    return (
        max(0, float(start) * SECONDS_PER_MILLISECOND),
        max(0, float(end) * SECONDS_PER_MILLISECOND),
        text,
    )


def model_path(settings: Config) -> Path:
    return (settings.whisper_model or DEFAULT_MODEL).expanduser().resolve()


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def fetch_model(settings: Config) -> None:
    if settings.whisper_model is not None:
        raise UserError(
            "whisper_model is set to your own file, so nothing is fetched. "
            "Fix: unset whisper_model to use the pinned model"
        )
    # Not model_path, which resolves links: a fetch through a link would delete or replace
    # the file it points to.
    path = DEFAULT_MODEL.expanduser()
    refuse_links(path)
    if path.is_symlink():
        raise UserError(f"{path} is a link. Fix: remove the link.")
    try:
        if path.is_file() and _sha256(path) == WHISPER_SHA256:
            return
        path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fetch-") as made:
            part = Path(made) / path.name
            with (
                urllib.request.urlopen(
                    WHISPER_URL, timeout=DOWNLOAD_TIMEOUT_SECONDS
                ) as reply,
                part.open("wb") as out,
            ):
                shutil.copyfileobj(reply, out)
            if _sha256(part) != WHISPER_SHA256:
                raise UserError(
                    "The downloaded captions model is not the pinned model, so it "
                    f"was not kept. Fix: run {FETCH_COMMAND} again, and if it keeps "
                    "happening, ask the builder to check the pin"
                )
            part.replace(path)
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The captions model could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {FETCH_COMMAND}"
        ) from None


TRANSCRIBERS: dict[str, Callable[[Config], Transcriber]] = {
    DEFAULT_TRANSCRIBER: lambda settings: FfmpegWhisper(
        model_path(settings), settings.captions_queue
    )
}


def chosen_transcriber() -> Transcriber:
    settings = config()
    name = settings.captions_transcriber
    if name not in TRANSCRIBERS:
        raise UserError(
            f"There is no transcriber {name}. Choose from: {', '.join(TRANSCRIBERS)}"
        )
    return TRANSCRIBERS[name](settings)


def chosen_language(option: str | None) -> str:
    language = option or config().captions_language
    if not re.fullmatch(LANGUAGE_PATTERN, language):
        raise UserError(f"{language} is not a language code. Fix: use auto, en, de, …")
    return language


def _source(transcriber: Transcriber) -> str:
    return fingerprint([transcriber.name, str(transcriber.model)])


def _cache_path(
    folder: Folder, file: File, transcriber: Transcriber, language: str
) -> Path:
    source = _source(transcriber).removeprefix("b2:")[:12]
    return folder.state / "cache/captions" / f"{file.id}-{source}-{language}.json"


def _timing(clips: list[Clip]) -> str:
    return fingerprint(
        [
            [c.slot, c.file, c.in_, c.out, _speed_fingerprint(c.speed)]
            + ([c.freeze, c.reverse] if c.freeze or c.reverse else [])
            for c in clips
        ]
    )


def _speed_fingerprint(speed: Speed) -> object:
    if isinstance(speed, list):
        return [key.model_dump() for key in speed]
    return speed


def _captions_path(folder: Folder) -> Path:
    return project_folder(folder) / "captions.json"


def stored(folder: Folder) -> Captions | None:
    path = _captions_path(folder)
    if not path.exists():
        return None
    found = Captions.load(path)
    return found if found.timing == _timing(load_revision(folder).clips) else None


def _cut_files(folder: Folder, clips: list[Clip]) -> dict[str, tuple[File, Video]]:
    known = {file.id: file for file in library(folder).files}
    found = {}
    for id in dict.fromkeys(clip.file for clip in clips):
        if id not in known:
            raise UserError(
                f"The cut uses {id}, which is not in the folder. Fix: pmag scan"
            )
        video = known[id].video
        if known[id].kind == "photo":
            continue
        if not video:
            raise UserError(f"{known[id].path} is not a video. Fix: pmag scan")
        found[id] = known[id], video
    return found


def to_reel(clips: list[Clip], heard: dict[str, list[Segment]]) -> list[Caption]:
    found = []
    for clip, reel_start in reel_starts(clips):
        found += _place(clip, reel_start, heard.get(clip.file, []))
    return sorted(found, key=lambda each: (each.start, each.end))


def _place(clip: Clip, reel_start: Seconds, segments: list[Segment]) -> list[Caption]:
    def reel_time(t: Seconds) -> Seconds:
        return round(reel_start + timing.reel_time(clip.speed, t - clip.in_), 3)

    if clip.freeze or clip.reverse:
        return []
    found = []
    for segment in segments:
        first, last = max(segment.start, clip.in_), min(segment.end, clip.out)
        if last > first:
            found.append(
                Caption(
                    start=reel_time(first),
                    end=reel_time(last),
                    text=segment.text,
                    clip=clip.slot,
                )
            )
    return found


class Result(NamedTuple):
    captions: Captions
    transcribed: int
    reused: bool


def _uncached(
    folder: Folder,
    files: dict[str, tuple[File, Video]],
    transcriber: Transcriber,
    language: str,
) -> dict[str, tuple[File, Video]]:
    return {
        id: found
        for id, found in files.items()
        if not _cache_path(folder, found[0], transcriber, language).exists()
    }


def pending(
    folder: Folder,
    language: str | None = None,
    transcriber: Transcriber | None = None,
) -> list[str]:
    transcriber = transcriber or chosen_transcriber()
    files = _cut_files(folder, load_revision(folder).clips)
    todo = _uncached(folder, files, transcriber, chosen_language(language))
    return [file.clip or id for id, (file, _) in todo.items()]


def make_captions(
    folder: Folder,
    language: str | None = None,
    transcriber: Transcriber | None = None,
) -> Result:
    language = chosen_language(language)
    transcriber = transcriber or chosen_transcriber()
    cut = load_revision(folder)
    done = stored(folder)
    source = _source(transcriber)
    if done and (done.language, done.source) == (language, source):
        return Result(done, 0, reused=True)
    files = _cut_files(folder, cut.clips)
    todo = _uncached(folder, files, transcriber, language)
    heard = {
        id: Transcript.load(_cache_path(folder, file, transcriber, language)).segments
        for id, (file, _) in files.items()
        if id not in todo
    }
    if todo:
        transcriber.check_ready()
        work = folder.state / "cache/captions"
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work, prefix="work-") as scratch:
            for id, (file, video) in todo.items():
                heard[id] = transcriber.transcribe(
                    original(folder, file),
                    video.start,
                    video.start + video.duration,
                    None if language == AUTO_LANGUAGE else language,
                    Path(scratch),
                )
                Transcript(segments=heard[id]).save(
                    _cache_path(folder, file, transcriber, language)
                )
    found = Captions(
        timing=_timing(cut.clips),
        language=language,
        model=transcriber.model.stem,
        source=source,
        captions=to_reel(cut.clips, heard),
    )
    found.save(_captions_path(folder))
    return Result(found, len(todo), reused=False)
