import json
import re
import tempfile
from collections.abc import Callable, Sequence
from http.client import HTTPException
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from pydantic import Field

from pocketmagpie import timing
from pocketmagpie.assemble import (
    Clip,
    Revision,
    heard_footage,
    load_revision,
    reel_starts,
)
from pocketmagpie.download import keep_pinned
from pocketmagpie.library import hash_of
from pocketmagpie.scan import File, Video, library, original
from pocketmagpie.sound import Placed, Spoken, voice_check
from pocketmagpie.sound.library import read_record, read_sound, sounds
from pocketmagpie.sound.mix import PlacedSpan, span_of
from pocketmagpie.sound.tracks import best_track, probe_sound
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
    fingerprint,
    tilde,
)
from pocketmagpie.timing import Speed
from pocketmagpie.tools import find_tool, run_tool

DEFAULT_MODEL = Path("~/.pocketmagpie/models/whisper/ggml-large-v3-turbo-q5_0.bin")
WHISPER_REPO_URL = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/"
    "5359861c739e955e79d9a303bcbc70fb988958b1"
)
WHISPER_URL = f"{WHISPER_REPO_URL}/{DEFAULT_MODEL.name}"
WHISPER_SHA256 = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"
LANGUAGE_MODEL = DEFAULT_MODEL.with_name("ggml-base-q5_1.bin")
LANGUAGE_URL = f"{WHISPER_REPO_URL}/{LANGUAGE_MODEL.name}"
LANGUAGE_SHA256 = "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898"
FETCH_COMMAND = "pmag models fetch whisper"
SECONDS_PER_CENTISECOND = 1e-2
TIMEOUT_BASE_SECONDS = 60
TIMEOUT_SECONDS_PER_SECOND = 10
WINDOW_SECONDS = 30
# On 460 noisy recordings in five languages and real clips, no wrong answer was surer
# than 0.796.
SURE_LANGUAGE = 0.85
LANGUAGE_LINE = re.compile(r"auto-detected language: (\w+) \(p = ([\d.]+)\)")
NOISE_MARKS = re.compile(r"^[\[(][^\])]*[\])]$")
# On one sung song, held words last up to 1.6 s and pauses between lines from 1.8 s.
LONGEST_WORD_SECONDS = 1.7
WORD_GOING_ON_SECONDS = 0.3
SPACELESS_LANGUAGES = {"zh", "ja", "th", "lo", "my", "yue"}
DTW_PRESETS = (
    *("tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en"),
    *("large.v1", "large.v2", "large.v3", "large.v3.turbo"),
)


class Segment(Spoken):
    words: list[Word] = Field(default_factory=list)


class Transcript(State):
    segments: list[Segment]


class Caption(State):
    start: Seconds
    end: Seconds
    text: str
    clip: int | None = None
    sound: str | None = None


class Captions(State):
    timing: str
    language: str
    model: str
    source: str
    captions: list[Caption]
    without_voice: list[str] = Field(default_factory=list)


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
        track = best_track(probe_sound(audio_source, self.run))
        if track is None:
            return []
        length = end - start
        scratch = scratch.resolve()
        wav = scratch / "audio.wav"
        timeout = TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * length
        # Fills in silence when the sound starts later than the picture, as on iPhone
        # clips, which otherwise puts every time early by that gap.
        self.run(
            *("ffmpeg", "-ss", f"{start:.6f}", "-t", f"{length:.6f}"),
            *("-i", audio_source, "-map", f"0:a:{track.number}"),
            *("-af", "aresample=async=1:first_pts=0", "-ar", "16000", "-ac", "1"),
            output=wav,
            folder=scratch,
            timeout=timeout,
        )
        if language in (None, AUTO_LANGUAGE) and length <= WINDOW_SECONDS:
            language = self._sure_language(wav, timeout)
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

    # With no language, whisper-cli reads the first 30 s twice with the large model: once to
    # find the language, and again for the words.
    def _sure_language(self, wav: Path, timeout: Seconds) -> str | None:
        model = LANGUAGE_MODEL.expanduser()
        if not model.is_file():
            return None
        log = self.run(
            *("whisper-cli", "-m", model, "-f", wav, "-l", AUTO_LANGUAGE, "-dl"),
            timeout=timeout,
            with_log=True,
        )
        found = LANGUAGE_LINE.search(log.decode(errors="replace"))
        return found[1] if found and float(found[2]) >= SURE_LANGUAGE else None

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
    pinned = (
        (WHISPER_URL, DEFAULT_MODEL, WHISPER_SHA256),
        (LANGUAGE_URL, LANGUAGE_MODEL, LANGUAGE_SHA256),
    )
    try:
        for url, path, sha256 in pinned:
            keep_pinned(
                *(url, path.expanduser(), sha256, FETCH_COMMAND),
                mismatch="The downloaded captions model is not the pinned model",
            )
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


def hearing_key(transcriber: Transcriber) -> list[str]:
    return [transcriber.name, str(transcriber.model), "whole window"]


def _source(transcriber: Transcriber) -> str:
    return fingerprint(hearing_key(transcriber))


def _transcripts(folder: Folder) -> Path:
    return folder.analysis / "captions"


def _cache_path(
    folder: Folder, heard: str, transcriber: Transcriber, language: str
) -> Path:
    source = _source(transcriber).removeprefix("b2:")[:12]
    return _transcripts(folder) / f"{heard}-{source}-{language}.json"


class _Voice(NamedTuple):
    use: Placed
    path: Path
    lines: list[Spoken] | None

    @property
    def cache_key(self) -> str:
        return f"sound-{hash_of(self.path).removeprefix('b2:')}"


def _placed_voices(cut: Revision) -> list[_Voice]:
    found = []
    for use in cut.sounds:
        if use.voice:
            path = sounds.check(use.sound)
            found.append(_Voice(use, path, read_record(path).lines))
    return found


def _timing(clips: list[Clip], voices: Sequence[_Voice] = ()) -> str:
    shots = [
        [c.slot, c.file, c.in_, c.out, _speed_fingerprint(c.speed)]
        + ([c.freeze, c.reverse] if c.freeze or c.reverse else [])
        + ([c.sound_before, c.sound_after] if c.sound_before or c.sound_after else [])
        for c in clips
    ]
    placed = [
        [each.use.sound, each.cache_key, each.use.at, each.use.length, each.use.align]
        for each in voices
    ]
    return fingerprint(shots + ([["voices", placed]] if placed else []))


def _speed_fingerprint(speed: Speed) -> object:
    if isinstance(speed, list):
        return [key.model_dump() for key in speed]
    return speed


def _captions_path(folder: Folder) -> Path:
    return folder.artifacts / "captions.json"


def stored(folder: Folder) -> Captions | None:
    path = _captions_path(folder)
    if not path.exists():
        return None
    found = Captions.load(path)
    cut = load_revision(folder)
    timing = _timing(cut.clips, _placed_voices(cut))
    return found if found.timing == timing else None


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


def to_reel(
    clips: list[Clip],
    heard: dict[str, list[Segment]],
    voices: list[Caption] | None = None,
    counted: Callable[[Clip, list[Segment]], list[Segment]] | None = None,
) -> list[Caption]:
    found = list(voices or [])
    for clip, reel_start in reel_starts(clips):
        segments = heard.get(clip.file, [])
        if counted:
            segments = counted(clip, segments)
        found += _place(clip, reel_start, segments)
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


def _voice_captions(
    voice: _Voice, span: PlacedSpan, lines: Sequence[Spoken]
) -> list[Caption]:
    begins, head, played = span
    found = []
    for line in lines:
        first, last = max(line.start, head), min(line.end, played)
        start = round(begins + first - head, 3)
        stop = round(begins + last - head, 3)
        if stop > start:
            found.append(
                Caption(start=start, end=stop, text=line.text, sound=voice.use.sound)
            )
    return found


def _unheard(
    folder: Folder, voices: list[_Voice], transcriber: Transcriber, language: str
) -> dict[str, _Voice]:
    return {
        each.cache_key: each
        for each in voices
        if not each.lines
        and not _cache_path(folder, each.cache_key, transcriber, language).exists()
    }


def _only_generated_voices_are_audible(cut: Revision, voices: list[_Voice]) -> bool:
    return (
        bool(voices)
        and all(each.lines for each in voices)
        and all(clip.sound is None for clip in cut.clips)
    )


class Result(NamedTuple):
    captions: Captions
    transcribed: int
    reused: bool
    not_heard: Sequence[str] = ()


def _uncached(
    folder: Folder,
    files: dict[str, tuple[File, Video]],
    transcriber: Transcriber,
    language: str,
) -> dict[str, tuple[File, Video]]:
    return {
        id: found
        for id, found in files.items()
        if not _cache_path(folder, found[0].id, transcriber, language).exists()
    }


class VoiceVerdict(State):
    no_voice: bool


def _verdict_path(folder: Folder, file: File) -> Path:
    name = f"{file.id}-voice-{voice_check.version()}.json"
    return _transcripts(folder) / name


def _known_without_voice(folder: Folder, file: File) -> bool:
    path = _verdict_path(folder, file)
    return path.exists() and VoiceVerdict.load(path).no_voice


def _is_without_voice(folder: Folder, file: File, video: Video, scratch: Path) -> bool:
    path = _verdict_path(folder, file)
    if not path.exists() and voice_check.can_check():
        source = original(folder, file)
        no_voice = voice_check.has_no_voice(source, video.duration, scratch)
        VoiceVerdict(no_voice=no_voice).save(path)
    return _known_without_voice(folder, file)


def _skips_still_hold(
    folder: Folder, done: Captions, cut: Revision, transcriber: Transcriber
) -> bool:
    if not done.without_voice:
        return True
    files = _cut_files(folder, cut.clips)
    unheard = _uncached(folder, files, transcriber, done.language).values()
    return set(done.without_voice) <= {_clip_name(file) for file, _ in unheard}


def _clip_name(file: File) -> str:
    return file.clip or file.id


def pending(
    folder: Folder,
    language: str | None = None,
    transcriber: Transcriber | None = None,
    every_clip: bool = False,
) -> list[str]:
    transcriber = transcriber or chosen_transcriber()
    language = chosen_language(language)
    cut = load_revision(folder)
    files = _cut_files(folder, cut.clips)
    todo = _uncached(folder, files, transcriber, language)
    unheard = _unheard(folder, _placed_voices(cut), transcriber, language)
    return [
        _clip_name(file)
        for file, _ in todo.values()
        if every_clip or not _known_without_voice(folder, file)
    ] + [each.use.sound for each in unheard.values()]


def _placed_captions(
    voices: list[_Voice], lines_of: Callable[[_Voice], Sequence[Spoken]]
) -> list[Caption]:
    found = []
    for voice in voices:
        span = span_of(voice.use, voice.path)
        found += _voice_captions(voice, span, lines_of(voice))
    return found


def _with_a_word_in_the_shot(clip: Clip, segments: list[Segment]) -> list[Segment]:
    heard_from, heard_to = heard_footage(clip)
    return [
        segment
        for segment in segments
        if not segment.words
        or any(
            heard_from - WORD_GOING_ON_SECONDS <= word.start < heard_to
            for word in segment.words
        )
    ]


class KnownWords(NamedTuple):
    lines: list[Caption]
    not_listened: list[int]
    lines_by_voice: list[list[Caption] | None]


def known_words(folder: Folder, cut: Revision) -> KnownWords:
    path = _captions_path(folder)
    language = Captions.load(path).language if path.exists() else chosen_language(None)
    transcriber = chosen_transcriber()

    def transcript(key: str) -> list[Segment] | None:
        cached = _cache_path(folder, key, transcriber, language)
        return Transcript.load(cached).segments if cached.exists() else None

    sounding = [clip for clip in cut.clips if clip.sound is not None]
    heard, unknown = {}, set()
    for id, (file, _) in _cut_files(folder, sounding).items():
        lines = transcript(file.id)
        if lines is not None:
            heard[id] = lines
        elif not _known_without_voice(folder, file):
            unknown.add(id)

    def captions_of(voice: _Voice) -> list[Caption] | None:
        lines = voice.lines or transcript(voice.cache_key)
        if not lines:
            return None
        return _voice_captions(voice, span_of(voice.use, voice.path), lines)

    lines_by_voice = [captions_of(voice) for voice in _placed_voices(cut)]
    spoken = [line for lines in lines_by_voice if lines for line in lines]
    return KnownWords(
        to_reel(cut.clips, heard, spoken, _with_a_word_in_the_shot),
        [clip.slot for clip in sounding if clip.file in unknown],
        lines_by_voice,
    )


def make_captions(
    folder: Folder,
    language: str | None = None,
    transcriber: Transcriber | None = None,
    every_clip: bool = False,
) -> Result:
    language = chosen_language(language)
    transcriber = transcriber or chosen_transcriber()
    cut = load_revision(folder)
    done = stored(folder)
    source = _source(transcriber)
    if (
        done
        and (done.language, done.source) == (language, source)
        and not (every_clip and done.without_voice)
        and _skips_still_hold(folder, done, cut, transcriber)
    ):
        return Result(done, 0, reused=True)
    files = _cut_files(folder, cut.clips)
    voices = _placed_voices(cut)
    todo = _uncached(folder, files, transcriber, language)
    unheard = _unheard(folder, voices, transcriber, language)
    heard = {
        id: Transcript.load(
            _cache_path(folder, file.id, transcriber, language)
        ).segments
        for id, (file, _) in files.items()
        if id not in todo
    }
    not_heard: list[str] = []
    silent = [
        id
        for id, (file, _) in todo.items()
        if not every_clip and _known_without_voice(folder, file)
    ]
    without_voice = [_clip_name(todo.pop(id)[0]) for id in silent]
    if todo or unheard:
        try:
            transcriber.check_ready()
        except UserError:
            if not _only_generated_voices_are_audible(cut, voices):
                raise
            not_heard = [_clip_name(file) for file, _ in todo.values()]
            todo = {}
    if todo or unheard:
        work = _transcripts(folder)
        work.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=work, prefix="work-") as scratch:

            def transcribe(
                key: str, source: Path, start: Seconds, end: Seconds
            ) -> list[Segment]:
                found = transcriber.transcribe(
                    source,
                    start,
                    end,
                    None if language == AUTO_LANGUAGE else language,
                    Path(scratch),
                )
                Transcript(segments=found).save(
                    _cache_path(folder, key, transcriber, language)
                )
                return found

            for id, (file, video) in list(todo.items()):
                if not every_clip and _is_without_voice(
                    folder, file, video, Path(scratch)
                ):
                    without_voice.append(_clip_name(file))
                    del todo[id]
                    continue
                heard[id] = transcribe(
                    file.id,
                    original(folder, file),
                    video.start,
                    video.start + video.duration,
                )
            for key, voice in unheard.items():
                transcribe(key, voice.path, 0, read_sound(voice.path))
    spoken = _placed_captions(
        voices,
        lambda voice: (
            voice.lines
            or Transcript.load(
                _cache_path(folder, voice.cache_key, transcriber, language)
            ).segments
        ),
    )
    found = Captions(
        timing=_timing(cut.clips, voices),
        language=language,
        model=transcriber.model.stem,
        source="" if not_heard else source,
        captions=to_reel(cut.clips, heard, spoken),
        without_voice=sorted(without_voice),
    )
    found.save(_captions_path(folder))
    return Result(found, len(todo) + len(unheard), reused=False, not_heard=not_heard)
