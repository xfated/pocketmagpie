from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie.library import read_once_until_changed
from pocketmagpie.sound import MEASURED_SECONDS
from pocketmagpie.state import Seconds
from pocketmagpie.tools import run_tool

RATE = 22050
STEP_SECONDS = 0.005
BRIGHT_ABOVE_HZ = 4000
AUDIBLE_RATIO = 0.03


class SoundFacts(NamedTuple):
    peak: Seconds
    loudness: float
    brightness: float
    rise: Seconds
    tail: Seconds


def decode(path: Path) -> np.ndarray:
    raw = run_tool(
        *("ffmpeg", "-i", path, "-t", str(MEASURED_SECONDS)),
        *("-ac", "1", "-ar", str(RATE), "-f", "f32le"),
    )
    return np.frombuffer(raw, dtype="<f4").astype(float)


@read_once_until_changed
def measure(path: Path) -> SoundFacts:
    samples = decode(path)
    if not len(samples) or not np.abs(samples).max():
        return SoundFacts(0, -120, 0, 0, 0)
    step = max(int(STEP_SECONDS * RATE), 1)
    steps = len(samples) // step
    if not steps:
        return SoundFacts(0, -120, 0, 0, 0)
    envelope = np.sqrt((samples[: steps * step].reshape(steps, step) ** 2).mean(axis=1))
    loudest = int(envelope.argmax())
    audible = np.flatnonzero(envelope >= envelope[loudest] * AUDIBLE_RATIO)
    spectrum = np.abs(np.fft.rfft(samples)) ** 2
    above = np.fft.rfftfreq(len(samples), 1 / RATE) >= BRIGHT_ABOVE_HZ
    return SoundFacts(
        peak=round(loudest * STEP_SECONDS, 3),
        loudness=round(
            float(20 * np.log10(max(np.sqrt((samples**2).mean()), 1e-6))), 1
        ),
        brightness=round(float(spectrum[above].sum() / spectrum.sum()), 3),
        rise=round(float(max(loudest - audible[0], 0) * STEP_SECONDS), 3),
        tail=round(float(max(audible[-1] - loudest, 0) * STEP_SECONDS), 3),
    )
