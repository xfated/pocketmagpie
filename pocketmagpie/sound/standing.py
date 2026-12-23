from itertools import pairwise
from typing import Literal

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import NDArray

from pocketmagpie.assemble import Revision, load_revision
from pocketmagpie.render import draft_reel
from pocketmagpie.sound import mix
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
FLOOR_POWER = 1e-10
SILENT_POWER = 1e-7
MOST_DECIBELS = 60.0
# The mix upmixes a mono source to stereo at 3 dB less on each side, so both sides of a
# comparison go through stereo.
AS_IN_THE_MIX = "aformat=channel_layouts=stereo"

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
    return float(np.clip(10 * np.log10(ratio), -MOST_DECIBELS, MOST_DECIBELS))


def _stands_out(effect: Powers, under: Powers) -> float:
    strongest = effect.max()
    counted = effect >= strongest * 10 ** (-COUNTED_UNDER_STRONGEST_DECIBELS / 10)
    if strongest <= 0:
        return -MOST_DECIBELS
    return _decibels(float(np.max(effect[counted] / (under[counted] + FLOOR_POWER))))


def _louder(effect: Powers, under: Powers) -> float | None:
    totals = under.sum(axis=1)
    heard = totals[totals > SILENT_POWER]
    if not len(heard):
        return None
    return _decibels(float(effect.sum(axis=1).max() / np.median(heard)))


def compare(effect: Powers, under: Powers) -> tuple[float, float | None]:
    louder = _louder(effect, under)
    return (
        round(_stands_out(effect, under), 1),
        None if louder is None else round(louder, 1),
    )


def problem(
    stands_out: float, louder: float | None, checks: CheckSettings
) -> Problem | None:
    if stands_out < checks.sound_buried:
        return "buried"
    if louder is not None and louder > checks.sound_loud:
        return "loud"
    return None


def _decoded(voices: mix.Voices, length: Seconds) -> Samples:
    raw = run_tool(
        "ffmpeg",
        *voices.inputs,
        *("-map", voices.output(0), *voices.filters(length, 0, AS_IN_THE_MIX)),
        *("-ac", "1", "-ar", str(RATE), "-f", "f32le"),
        timeout=60 + 10 * length,
    )
    return np.frombuffer(raw, np.float32)


def _all_but_placed_sounds(cut: Revision, reel: mix.Reel) -> mix.Voices:
    sources = (mix.song_voice, mix.clip_voices, mix.inset_voices)
    return mix.join(*(source(cut, reel, []) for source in sources))


def measured_sounds(
    cut: Revision, reel: mix.Reel, checks: CheckSettings
) -> SoundLevels:
    length = round(reel.length * RATE)
    under_voices = _all_but_placed_sounds(cut, reel)
    under = band_powers(_decoded(under_voices, reel.length), length)
    found = SoundLevels(sounds=[], warnings=[])
    for number, use in enumerate(cut.sounds, 1):
        voice = mix.effect_voice_of(number, use, reel, found.warnings)
        if voice is None:
            continue
        alone = _decoded(mix.Voices([voice]), reel.length)
        stands_out, louder = compare(band_powers(alone, length), under)
        found.sounds.append(
            SoundLevel(
                number=number,
                sound=use.sound,
                at=use.at,
                stands_out=stands_out,
                louder=louder,
                problem=problem(stands_out, louder, checks),
            )
        )
    return found


def sound_levels(folder: Folder) -> SoundLevels:
    cut = load_revision(folder)
    if not cut.sounds:
        return SoundLevels(sounds=[], warnings=[])
    required_tools("ffmpeg", "ffprobe")
    checks = folder_settings(folder).checks
    return measured_sounds(cut, draft_reel(folder, cut), checks)
