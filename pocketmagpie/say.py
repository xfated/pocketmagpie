import json
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie import localmodel
from pocketmagpie.localmodel import ModelList
from pocketmagpie.sound import Spoken
from pocketmagpie.sound.library import SoundRecord, check_free_name, store_sound
from pocketmagpie.sound.retro import CHIME_SECONDS, chime_notes
from pocketmagpie.sound.room import (
    TREATED_RATE,
    Treatment,
    treated,
    under_the_peak_limit,
    wav_bytes,
)
from pocketmagpie.state import (
    HealthSettings,
    Seconds,
    State,
    UserError,
    replace_file,
    tilde,
)
from pocketmagpie.tools import run_program

MODEL_FOLDER = Path("~/.pocketmagpie/models/voice/kokoro-82m")
FETCH_COMMAND = "pmag models fetch voice"
ENGINE = Path(__file__).parent / "engines/say_onnx.py"
MODEL_LIST = Path(__file__).parent / "engines/say_models.json"
PRESETS = Path(__file__).with_name("voice_presets.json")
MODEL_NAME = "voice model"
DEFAULT_VOICE = "emma"
DEFAULT_STYLE = "plain"
ACCENTS = {"a": "US", "b": "UK"}
LANGUAGES = {"US": "en-us", "UK": "en-gb"}
MOST_CHARACTERS = 5000
SLOWEST, FASTEST = 0.5, 2.0
SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\b(?:St|Dr|Mr|Ms)\.)(?<!\bMrs\.)\s+")
SENTENCE_PAUSE_SECONDS = 0.25
LINE_PAUSE_SECONDS = 0.5
# The four levels and times below are those of the sample the user heard and chose.
SPEECH_RMS = 0.11
QUIET_BELOW_PEAK = 0.02
CHIME_LEVEL = 0.16
CHIME_LEAD_SECONDS = 1.35
LEAD_SECONDS = 0.1
TAIL_SECONDS = 0.3
LOAD_SECONDS = 300
SECONDS_PER_CHARACTER = 0.5


class VoicePreset(State):
    model: str
    about: str


class Style(Treatment):
    about: str
    speed: float = Field(ge=SLOWEST, le=FASTEST)
    chime: bool = False


class Presets(State):
    voices: dict[str, VoicePreset]
    styles: dict[str, Style]


class VoiceChoice(NamedTuple):
    name: str
    accent: str
    about: str


class Sentence(NamedTuple):
    text: str
    pause: Seconds


class Said(NamedTuple):
    path: Path
    lines: list[Spoken]
    speed: float
    chime: bool


class _Reply(State):
    lines: list[Spoken]


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path() -> Path:
    return MODEL_FOLDER.expanduser().resolve()


def presets() -> Presets:
    return Presets.load(PRESETS)


def voices() -> list[VoiceChoice]:
    return [
        VoiceChoice(name, ACCENTS[each.model[0]], each.about)
        for name, each in presets().voices.items()
    ]


def fetch_model(run: Callable[..., None] = run_program) -> None:
    localmodel.fetch_pinned(
        model_list(), model_path(), ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )


def sentences(text: str) -> list[Sentence]:
    found: list[Sentence] = []
    for line in text.splitlines():
        pause = LINE_PAUSE_SECONDS
        for part in SENTENCE_END.split(line.strip()):
            if re.search(r"\w", part):
                found.append(Sentence(part, pause if found else 0))
                pause = SENTENCE_PAUSE_SECONDS
    return found


def _chosen[Preset](kind: str, name: str, known: dict[str, Preset]) -> Preset:
    if name not in known:
        listed = ", ".join(known)
        raise UserError(f"There is no {kind} {name}. Fix: choose from {listed}")
    return known[name]


def _checked(text: str, speed: float) -> list[Sentence]:
    if not SLOWEST <= speed <= FASTEST:
        raise UserError(f"--speed is from {SLOWEST:g} to {FASTEST:g}, not {speed:g}.")
    if len(text.strip()) > MOST_CHARACTERS:
        raise UserError(
            f"The text can be at most {MOST_CHARACTERS} characters. "
            "Fix: say it in parts, one sound each"
        )
    found = sentences(text)
    if not found:
        raise UserError("There are no words to say. Fix: give the text in quotes")
    return found


def _at_speech_level(samples: np.ndarray) -> np.ndarray:
    loudness = np.abs(samples)
    spoken = samples[loudness > QUIET_BELOW_PEAK * loudness.max()]
    if not len(spoken):
        return samples
    gain = SPEECH_RMS / np.sqrt(np.mean(spoken**2))
    return np.asarray(samples * gain, dtype=float)


def _with_chime(samples: np.ndarray) -> np.ndarray:
    chime = CHIME_LEVEL * chime_notes(TREATED_RATE, CHIME_SECONDS)
    length = max(len(samples), len(chime))
    made = np.pad(samples, ((0, length - len(samples)), (0, 0)))
    made[: len(chime)] += chime[:, None]
    return made


def styled(
    speech: Path, lines: list[Spoken], style: Style, chime: bool
) -> tuple[bytes, list[Spoken]]:
    lead = CHIME_LEAD_SECONDS if chime else LEAD_SECONDS
    voice = treated(speech, style, silent_before=lead, silent_after=TAIL_SECONDS)
    samples = under_the_peak_limit(_at_speech_level(voice))
    if chime:
        samples = under_the_peak_limit(_with_chime(samples))
    moved = [
        Spoken(
            start=round(line.start + lead, 3),
            end=round(line.end + lead, 3),
            text=line.text,
        )
        for line in lines
    ]
    return wav_bytes(samples), moved


def check_ready(voice: str, run: Callable[..., None] = run_program) -> None:
    if not localmodel.runs_here():
        raise UserError(
            "Speech from text needs a Mac with Apple silicon. Fix: record the words "
            "and add them with: pmag sounds add <file>"
        )
    needed = ["onnx/model.onnx", f"voices/{voice}.bin"]
    if not all((model_path() / each).is_file() for each in needed):
        raise UserError(
            f"The voice model is missing: {tilde(model_path())}. Fix: run: "
            f"{FETCH_COMMAND}"
        )
    localmodel.ensure_packages(ENGINE, MODEL_NAME, FETCH_COMMAND, run)


def say_sound(
    text: str,
    name: str,
    voice: str = DEFAULT_VOICE,
    style: str = DEFAULT_STYLE,
    *,
    limits: HealthSettings,
    speed: float | None = None,
    chime: bool | None = None,
    run: Callable[..., None] = run_program,
) -> Said:
    known = presets()
    model = _chosen("voice", voice, known.voices).model
    chosen = _chosen("style", style, known.styles)
    speed = chosen.speed if speed is None else speed
    chime = chosen.chime if chime is None else chime
    spoken = _checked(text, speed)
    check_free_name(name)
    check_ready(model, run)
    with tempfile.TemporaryDirectory(prefix="pmag-say-") as made:
        scratch = Path(made)
        request, wav, reply = (
            scratch / "request.json",
            scratch / "speech.wav",
            scratch / "reply.json",
        )
        asked = {
            "model": str(model_path()),
            "voice": model,
            "lang": LANGUAGES[ACCENTS[model[0]]],
            "speed": speed,
            "sentences": [each._asdict() for each in spoken],
        }
        request.write_text(json.dumps(asked))
        localmodel.run_engine(
            run,
            ENGINE,
            ["say", request, wav, reply],
            what=MODEL_NAME,
            failure="could not say it",
            timeout=LOAD_SECONDS + SECONDS_PER_CHARACTER * len(text),
            scratch=scratch,
            settings=limits,
        )
        lines = _Reply.load(reply).lines
        if len(lines) != len(spoken) or not wav.is_file():
            raise UserError("The voice model gave a reply that is not one line each.")
        content, lines = styled(wav, lines, chosen, chime)
    record = SoundRecord(role="voice", source="made", licence="own", lines=lines)
    path = store_sound(name, record, lambda target: replace_file(target, content))
    return Said(path, lines, speed, chime)
