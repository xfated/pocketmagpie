import json
import re
import tempfile
from collections.abc import Callable
from http.client import HTTPException
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from pydantic import Field

from pocketmagpie import timing
from pocketmagpie.assemble import Clip, heard_footage, load_revision, reel_starts
from pocketmagpie.download import download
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
    Word,
    config,
    file_sha256,
    fingerprint,
    refuse_own_link,
    tilde,
)
from pocketmagpie.timing import Speed
from pocketmagpie.tools import find_tool, run_tool

DEFAULT_MODEL = Path("~/.pocketmagpie/models/whisper/ggml-large-v3-turbo-q5_0.bin")
WHISPER_URL = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/"
    "5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin"
)
WHISPER_SHA256 = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"
FETCH_COMMAND = "pmag models fetch whisper"
SECONDS_PER_CENTISECOND = 1e-2
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 10
NOISE_MARKS = re.compile(r"^[\[(][^\])]*[\])]$")
# On one sung song, held words last up to 1.6 s and pauses between lines from 1.8 s.
LONGEST_WORD_SECONDS = 1.7
SPACELESS_LANGUAGES = {"zh", "ja", "th", "lo", "my", "yue"}
DTW_PRESETS = (
    *("tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en"),
    *("large.v1", "large.v2", "large.v3", "large.v3.turbo"),
)


class Segment(State):
    start: Seconds = Field(ge=0)
    end: Seconds = Field(ge=0)
    text: str
    words: list[Word] = Field(default_factory=list)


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


class WhisperCli:
    name = DEFAULT_TRANSCRIBER

    def __init__(
        self,
        model: Path,
        run: Callable[..., bytes] = run_tool,
        find: Callable[[str], str | None] = find_tool,
    ) -> None:
        self.model = model
        self.run = run
        self.find = find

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
        scratch = scratch.resolve()
        wav = scratch / "audio.wav"
        timeout = TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * length
        # Fills in silence when the sound starts later than the picture, as on iPhone
        # clips, which otherwise puts every time early by that gap.
        self.run(
            *("ffmpeg", "-ss", f"{start:.6f}", "-t", f"{length:.6f}"),
            *("-i", audio_source, "-map", "0:a:0"),
            *("-af", "aresample=async=1:first_pts=0", "-ar", "16000", "-ac", "1"),
            output=wav,
            folder=scratch,
            timeout=timeout,
        )
        words = scratch / "words"
        # -nfa: the word times need flash attention off. -mc 0: with earlier text as
        # context it skipped spoken intros and merged lines on a real song.
        self.run(
            *("whisper-cli", "-m", self.model, "-f", wav),
            *("-l", language or AUTO_LANGUAGE, "-ojf", "-of", str(words)),
            *("-nfa", "-dtw", dtw_preset(self.model), "-mc", "0", "-np"),
            timeout=timeout,
        )
        found = words.with_suffix(".json")
        if not found.exists():
            raise UserError(
                "whisper-cli wrote no speech text. Fix: update it with: "
                "brew upgrade whisper.cpp"
            )
        return lines_of_words(found.read_bytes(), length)

    def check_ready(self) -> None:
        if self.find("whisper-cli") is None:
            raise UserError(
                "There is no whisper-cli, so speech can't be turned into text. "
                "Fix: brew install whisper.cpp, or run: just setup"
            )
        if not self.model.is_file():
            raise UserError(
                f"The speech model is missing: {tilde(self.model)}. Fix: put "
                f"{DEFAULT_MODEL.name} there, or run: {FETCH_COMMAND}"
            )
        dtw_preset(self.model)


def dtw_preset(model: Path) -> str:
    name = re.sub(r"-q\d+_\w+$", "", model.stem.removeprefix("ggml-")).replace("-", ".")
    if not model.stem.startswith("ggml-") or name not in DTW_PRESETS:
        raise UserError(
            f"{model.name} is not a model whisper-cli can time words with. "
            "Fix: use a model named ggml-<size>.bin, such as ggml-base.en.bin or "
            f"ggml-large-v3-turbo-q5_0.bin (sizes: {', '.join(DTW_PRESETS)})"
        )
    return name


def _decoded(text: bytes) -> str:
    return text.decode("utf-8", errors="replace").strip()


def _has_letter(text: bytes) -> bool:
    return bool(re.search(r"\w|\ufffd", _decoded(text)))


# whisper-cli can split one character over two tokens, so tokens stay bytes until joined.
def _ends_mid_character(text: bytes) -> bool:
    try:
        text.decode("utf-8")
    except UnicodeDecodeError as error:
        return error.reason == "unexpected end of data"
    return False


def _starts_word(token: bytes, word: bytes, spaceless: bool) -> bool:
    if token.startswith(b" "):
        return True
    if not spaceless or _ends_mid_character(word):
        return False
    inside_latin_word = word[-1:].isalnum() and token[:1].isalnum()
    return _has_letter(word) and _has_letter(token) and not inside_latin_word


HeardWord = tuple[Seconds, bytes]


def _heard_words(tokens: list[dict[str, Any]], spaceless: bool) -> list[HeardWord]:
    heard: list[HeardWord] = []
    for token in tokens:
        if token["text"].startswith("[_"):
            continue
        text = token["text"].encode("utf-8", errors="surrogateescape")
        if not heard or _starts_word(text, heard[-1][1], spaceless):
            heard.append((max(0, token["t_dtw"] * SECONDS_PER_CENTISECOND), text))
        else:
            start, word = heard[-1]
            heard[-1] = start, word + text
    return heard


def _split_at_gaps(heard: list[HeardWord]) -> list[list[HeardWord]]:
    lines: list[list[HeardWord]] = []
    for each in heard:
        if lines and each[0] - lines[-1][-1][0] <= LONGEST_WORD_SECONDS:
            lines[-1].append(each)
        else:
            lines.append([each])
    return lines


def lines_of_words(raw: bytes, length: Seconds) -> list[Segment]:
    done = json.loads(raw.decode("utf-8", errors="surrogateescape"), strict=False)
    spaceless = done["result"]["language"] in SPACELESS_LANGUAGES
    lines = [
        line
        for each in done["transcription"]
        for line in _split_at_gaps(_heard_words(each["tokens"], spaceless))
    ]
    next_starts = [line[0][0] for line in lines[1:]] + [length]
    found = []
    for line, next_start in zip(lines, next_starts, strict=False):
        joined = b"".join(word for _, word in line)
        text = _decoded(joined)
        if not _has_letter(joined) or NOISE_MARKS.match(text):
            continue
        start = line[0][0]
        end = min(line[-1][0] + LONGEST_WORD_SECONDS, next_start, length)
        found.append(
            Segment(
                start=start,
                end=max(start, end),
                text=text,
                words=[Word(start=at, text=_decoded(word)) for at, word in line],
            )
        )
    return found


def model_path(settings: Config) -> Path:
    return (settings.whisper_model or DEFAULT_MODEL).expanduser().resolve()


def fetch_model(settings: Config) -> None:
    if settings.whisper_model is not None:
        raise UserError(
            "whisper_model is set to your own file, so nothing is fetched. "
            "Fix: unset whisper_model to use the pinned model"
        )
    # Not model_path, which resolves links: a fetch through a link would delete or replace
    # the file it points to.
    path = DEFAULT_MODEL.expanduser()
    refuse_own_link(path)
    try:
        if path.is_file() and file_sha256(path) == WHISPER_SHA256:
            return
        path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent, prefix=".fetch-") as made:
            part = Path(made) / path.name
            download(WHISPER_URL, part)
            if file_sha256(part) != WHISPER_SHA256:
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
    DEFAULT_TRANSCRIBER: lambda settings: WhisperCli(model_path(settings))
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
            + (
                [c.sound_before, c.sound_after]
                if c.sound_before or c.sound_after
                else []
            )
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
        if known[id].kind == "photo":
            continue
        video = known[id].video
        if not video:
            raise UserError(f"{known[id].path} is not a video. Fix: pmag scan")
        found[id] = known[id], video
    return found


def to_reel(clips: list[Clip], heard: dict[str, list[Segment]]) -> list[Caption]:
    found = []
    for clip, reel_start in reel_starts(clips):
        found += _place(clip, reel_start, heard.get(clip.file, []))
    end = round(sum(clip.length for clip in clips), 3)
    inside = [
        each.model_copy(update={"start": max(0, each.start), "end": min(end, each.end)})
        for each in found
        if each.end > 0 and each.start < end
    ]
    return sorted(inside, key=lambda each: (each.start, each.end))


def _place(clip: Clip, reel_start: Seconds, segments: list[Segment]) -> list[Caption]:
    def reel_time(t: Seconds) -> Seconds:
        return round(reel_start + timing.reel_time(clip.speed, t - clip.in_), 3)

    if clip.freeze or clip.reverse:
        return []
    found = []
    heard_from, heard_to = heard_footage(clip)
    for segment in segments:
        first, last = max(segment.start, heard_from), min(segment.end, heard_to)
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
