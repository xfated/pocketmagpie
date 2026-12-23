import json
import re
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from pocketmagpie import localmodel
from pocketmagpie.localmodel import ModelList
from pocketmagpie.sound import Spoken
from pocketmagpie.sound.library import SoundRecord, check_free_name, store_sound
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
MODEL_NAME = "voice model"
DEFAULT_VOICE = "af_heart"
ACCENTS = {"a": "US", "b": "UK"}
LANGUAGES = {"US": "en-us", "UK": "en-gb"}
MOST_CHARACTERS = 5000
SLOWEST, FASTEST = 0.5, 2.0
SENTENCE_PAUSE_SECONDS = 0.25
LINE_PAUSE_SECONDS = 0.5
PEAK_DECIBELS = -3
LOAD_SECONDS = 300
SECONDS_PER_CHARACTER = 0.5


class VoiceChoice(NamedTuple):
    voice: str
    accent: str


class Sentence(NamedTuple):
    text: str
    pause: Seconds


class Said(NamedTuple):
    path: Path
    lines: list[Spoken]


class _Reply(State):
    lines: list[Spoken]


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def model_path() -> Path:
    return MODEL_FOLDER.expanduser().resolve()


def voices() -> list[VoiceChoice]:
    names = [
        Path(file).stem for file in model_list().files if file.startswith("voices/")
    ]
    return [VoiceChoice(name, ACCENTS[name[0]]) for name in names]


def fetch_model(run: Callable[..., None] = run_program) -> None:
    localmodel.fetch_pinned(
        model_list(), model_path(), ENGINE, MODEL_NAME, FETCH_COMMAND, run
    )


def sentences(text: str) -> list[Sentence]:
    found: list[Sentence] = []
    for line in text.splitlines():
        pause = LINE_PAUSE_SECONDS
        for part in re.split(r"(?<=[.!?])\s+", line.strip()):
            if re.search(r"\w", part):
                found.append(Sentence(part, pause if found else 0))
                pause = SENTENCE_PAUSE_SECONDS
    return found


def _checked(text: str, voice: str, speed: float) -> list[Sentence]:
    known = {each.voice for each in voices()}
    if voice not in known:
        listed = ", ".join(each.voice for each in voices())
        raise UserError(f"There is no voice {voice}. Fix: choose from {listed}")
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
    voice: str,
    speed: float,
    limits: HealthSettings,
    run: Callable[..., None] = run_program,
) -> Said:
    spoken = _checked(text, voice, speed)
    check_free_name(name)
    check_ready(voice, run)
    with tempfile.TemporaryDirectory(prefix="pmag-say-") as made:
        scratch = Path(made)
        request, wav, reply = (
            scratch / "request.json",
            scratch / "speech.wav",
            scratch / "reply.json",
        )
        asked = {
            "model": str(model_path()),
            "voice": voice,
            "lang": LANGUAGES[ACCENTS[voice[0]]],
            "speed": speed,
            "peak_decibels": PEAK_DECIBELS,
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
        record = SoundRecord(role="voice", source="made", licence="own", lines=lines)
        path = store_sound(
            name, record, lambda target: replace_file(target, wav.read_bytes())
        )
    return Said(path, lines)
