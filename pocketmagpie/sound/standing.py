from concurrent.futures import ThreadPoolExecutor
from itertools import pairwise
from typing import Literal

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.render import draft_reel
from pocketmagpie.sound import mix
from pocketmagpie.sound.loudness import limiter
from pocketmagpie.state import (
    CheckSettings,
    Folder,
    Seconds,
    State,
    folder_settings,
)
from pocketmagpie.tools import required_tools, run_tool

RATE = 32000
WINDOW_SAMPLES = RATE // 10
HOP_SAMPLES = WINDOW_SAMPLES // 2
WINDOWS_AT_ONCE = 512
BAND_EDGES_HZ = (40, 150, 300, 600, 1200, 2400, 4800, 9600, 16000)
COUNTED_UNDER_STRONGEST_DECIBELS = 30
SILENT_POWER = 1e-6
MOST_DECIBELS = 60.0
DECODED_AT_ONCE = 4

Powers = NDArray[np.float64]
Samples = NDArray[np.float32] | NDArray[np.float64]
Problem = Literal["buried", "loud"]


class SoundLevel(State):
    number: int
    sound: str
    at: Seconds
    stands_out: float
    louder: float | None
    problem: Problem | None


class SoundLevels(State):
    sounds: list[SoundLevel]
    warnings: list[str]


def band_powers(samples: Samples, length: int) -> Powers:
    padded = np.zeros(HOP_SAMPLES + length + WINDOW_SAMPLES)
    kept = samples[:length]
    padded[HOP_SAMPLES : HOP_SAMPLES + len(kept)] = kept
    windows = sliding_window_view(padded, WINDOW_SAMPLES)[::HOP_SAMPLES]
    taper = np.hanning(WINDOW_SAMPLES)
    scale = 2 / (WINDOW_SAMPLES * np.sum(taper**2))
    hertz = np.fft.rfftfreq(WINDOW_SAMPLES, 1 / RATE)
    bands = [(hertz >= low) & (hertz < high) for low, high in pairwise(BAND_EDGES_HZ)]
    found = []
    for first in range(0, len(windows), WINDOWS_AT_ONCE):
        spectrum = np.fft.rfft(windows[first : first + WINDOWS_AT_ONCE] * taper)
        power = np.abs(spectrum) ** 2 * scale
        found.append(np.stack([power[:, band].sum(axis=1) for band in bands], axis=1))
    return np.concatenate(found)


def _decibels(ratio: float) -> float:
    if ratio <= 0:
        return -MOST_DECIBELS
    decibels = np.clip(10 * np.log10(ratio), -MOST_DECIBELS, MOST_DECIBELS)
    return round(float(decibels), 1)


def _stands_out(effect: Powers, under: Powers) -> float:
    counted = effect >= effect.max() * 10 ** (-COUNTED_UNDER_STRONGEST_DECIBELS / 10)
    return _decibels(float(np.max(effect[counted] / (under[counted] + SILENT_POWER))))


def _louder(effect: Powers, under: Powers) -> float | None:
    totals = under.sum(axis=1)
    heard = totals[totals > SILENT_POWER]
    if not len(heard):
        return None
    return _decibels(float(effect.sum(axis=1).max() / np.median(heard)))


def compare(effect: Powers, under: Powers) -> tuple[float, float | None]:
    return _stands_out(effect, under), _louder(effect, under)


def problem(
    stands_out: float, louder: float | None, checks: CheckSettings
) -> Problem | None:
    if stands_out < checks.sound_buried:
        return "buried"
    if louder is not None and louder > checks.sound_loud:
        return "loud"
    return None


def _heard_powers(voices: mix.Voices, length: Seconds) -> Powers:
    # ffmpeg turns mono into stereo at 3 dB less on each side, so both sides of a comparison
    # go through stereo.
    as_mixed = [] if voices.mixed else [mix.fade_tail(length), limiter()]
    last = ",".join([*as_mixed, mix.STEREO])
    raw = run_tool(
        "ffmpeg",
        *voices.inputs,
        *("-map", voices.output(0), *voices.filters(length, 0, last)),
        *("-t", f"{length:.6f}", "-ar", str(RATE), "-f", "f32le"),
        timeout=60 + 10 * length,
    )
    left, right = np.frombuffer(raw, np.float32).reshape(-1, 2).T
    samples = round(length * RATE)
    return band_powers(left, samples) + band_powers(right, samples)


def measured_sounds(
    cut: Revision, reel: mix.Reel, checks: CheckSettings
) -> SoundLevels:
    warnings: list[str] = []
    placed = [
        (number, use, voice)
        for number, use in enumerate(cut.sounds, 1)
        if (voice := mix.effect_voice_of(number, use, reel, warnings))
    ]
    each_alone = [mix.Voices([voice]) for _, _, voice in placed]
    spoken = [voice for _, use, voice in placed if use.voice]
    everything_else = mix.voices(
        cut.model_copy(update={"sounds": []}), reel, []
    ).also_ducked_by(spoken)
    with ThreadPoolExecutor(DECODED_AT_ONCE) as pool:
        under, *alone = pool.map(
            lambda heard: _heard_powers(heard, reel.length),
            [everything_else, *each_alone],
        )
    found = []
    for (number, use, _), effect in zip(placed, alone, strict=True):
        stands_out, louder = compare(effect, under)
        found_problem = problem(stands_out, louder, checks)
        if use.voice and found_problem == "loud":
            found_problem = None
        found.append(
            SoundLevel(
                number=number,
                sound=use.sound,
                at=use.at,
                stands_out=stands_out,
                louder=louder,
                problem=found_problem,
            )
        )
    return SoundLevels(sounds=found, warnings=warnings)


def sound_levels(folder: Folder) -> SoundLevels:
    cut = load_revision(folder)
    if not cut.sounds:
        return SoundLevels(sounds=[], warnings=[])
    required_tools("ffmpeg", "ffprobe")
    checks = folder_settings(folder).checks
    return measured_sounds(cut, draft_reel(folder, cut), checks)
