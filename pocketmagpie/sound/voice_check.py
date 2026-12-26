from collections.abc import Callable
from functools import cache
from http.client import HTTPException
from importlib.util import find_spec
from pathlib import Path

import numpy as np

from pocketmagpie.download import keep_pinned
from pocketmagpie.sound import yamnet
from pocketmagpie.sound.timeline import (
    GROUPS,
    TIMEOUT_BASE_SECONDS,
    TIMEOUT_SECONDS_PER_SECOND,
    Label,
    Window,
    YamnetClassifier,
)
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import Seconds, UserError, short_fingerprint
from pocketmagpie.tools import run_tool

MODEL = Path("~/.pocketmagpie/models/sounds/silero_vad.onnx")
MODEL_URL = (
    "https://huggingface.co/onnx-community/silero-vad/resolve/"
    "e71cae966052b992a7eca6b17738916ce0eca4ec/onnx/model.onnx"
)
MODEL_SHA256 = "a4a068cd6cf1ea8355b84327595838ca748ec29a25bc91fc82e6c299ccdc5808"
MODEL_BYTES = 2_243_022
FETCH_COMMAND = yamnet.FETCH_COMMAND

# Silero VAD 5 takes exactly this many samples at this rate, after the last ones of the
# window before.
RATE = 16000
WINDOW_SAMPLES = 512
CONTEXT_SAMPLES = 64
STATE_SHAPE = (2, 1, 128)

VOICE_KINDS: tuple[Label, ...] = ("speech", "chatter", "shouting", "singing")
VOICES_OUTSIDE_THE_KINDS = {
    *("child_speech_kid_speaking", "conversation", "narration_monologue"),
    *("babbling", "speech_synthesizer", "whispering", "bellow", "whoop"),
    *("child_singing", "synthetic_singing", "rapping", "chant"),
}
VOICE_NAMES = VOICES_OUTSIDE_THE_KINDS | {
    name for kind in VOICE_KINDS for name in GROUPS[kind]
}
FAINTEST_VOICE_SCORE = 0.1
FAINTEST_SPEECH_CHANCE = 0.3


def model_path() -> Path:
    return MODEL.expanduser()


def version() -> str:
    return short_fingerprint(
        [
            *(MODEL_SHA256, FAINTEST_SPEECH_CHANCE),
            *(yamnet.MODEL_SHA256, FAINTEST_VOICE_SCORE, sorted(VOICE_NAMES)),
        ]
    )


def fetch_model() -> None:
    try:
        keep_pinned(MODEL_URL, model_path(), MODEL_SHA256, FETCH_COMMAND, MODEL_BYTES)
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The voice check could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {FETCH_COMMAND}"
        ) from None


def can_check() -> bool:
    installed = find_spec("onnxruntime") and find_spec("ai_edge_litert")
    return bool(installed) and all(
        path.is_file() for path in (model_path(), yamnet.model_path())
    )


def has_no_voice(source: Path, duration: Seconds, scratch: Path) -> bool:
    track = best_track(probe_sound(source))
    if track is None:
        return True
    wav = scratch.resolve() / "voice-check.wav"
    run_tool(
        *("ffmpeg", "-i", source, "-map", f"0:a:{track.number}"),
        *("-ar", str(RATE), "-ac", "1"),
        output=wav,
        folder=wav.parent,
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * duration,
    )
    return both_hear_no_voice(
        YamnetClassifier().classify(wav), speech_chances(_samples(wav))
    )


def both_hear_no_voice(windows: list[Window], chances: list[float]) -> bool:
    voice = max(
        (each.scores.get(n, 0.0) for each in windows for n in VOICE_NAMES), default=0
    )
    return voice < FAINTEST_VOICE_SCORE and (
        max(chances, default=0) < FAINTEST_SPEECH_CHANCE
    )


def _samples(wav: Path) -> np.ndarray:
    raw = run_tool("ffmpeg", "-i", wav, "-f", "f32le")
    return np.frombuffer(raw, np.float32)


def speech_chances(samples: np.ndarray) -> list[float]:
    chance_of = _speech_scorer(model_path())
    state = np.zeros(STATE_SHAPE, np.float32)
    padded = np.pad(samples, (CONTEXT_SAMPLES, -len(samples) % WINDOW_SAMPLES))
    chances = []
    for start in range(0, len(padded) - CONTEXT_SAMPLES, WINDOW_SAMPLES):
        window = padded[start : start + CONTEXT_SAMPLES + WINDOW_SAMPLES]
        chance, state = chance_of(window, state)
        chances.append(chance)
    return chances


type SpeechScorer = Callable[[np.ndarray, np.ndarray], tuple[float, np.ndarray]]


@cache
def _speech_scorer(model: Path) -> SpeechScorer:
    # Imported here because it takes long to load, and a Mac doesn't install it.
    import onnxruntime

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 1
    session = onnxruntime.InferenceSession(
        str(model), options, providers=["CPUExecutionProvider"]
    )
    rate = np.array(RATE, np.int64)

    def score(window: np.ndarray, state: np.ndarray) -> tuple[float, np.ndarray]:
        chance, after = session.run(
            None, {"input": window[None], "state": state, "sr": rate}
        )
        return float(chance[0, 0]), after

    return score
