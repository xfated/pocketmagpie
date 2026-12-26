import math
import random
from functools import cache
from pathlib import Path
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    coloured_on_reel,
    covered_frames,
    effect,
    enabled_on,
    layers_over_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Key, on_frames, sendcmd_script
from pocketmagpie.layers import film

PEAK_GAIN_AT_FULL_STRENGTH = 0.18
SWING_LIMIT = 0.75
WOBBLE_HZ = (4.0, 10.0)
WOBBLE_PARTS = 5
WOBBLE_SHARE = 0.5
DRIFT_HZ = (0.15, 0.4)
DRIFT_SHARE = 0.2
DIP_WINDOW_SECONDS = 0.6
DIP_CHANCE = 0.3
DIP_SECONDS = 0.1
DIP_SHARE = 0.3
GAIN_OPTIONS = ["rr", "gg", "bb"]


@cache
def _waves(seed: int) -> list[tuple[float, float, float]]:
    rng = random.Random(f"{seed}:waves")
    wobble = [
        (hz, WOBBLE_SHARE * WOBBLE_HZ[0] / hz / WOBBLE_PARTS)
        for hz in (rng.uniform(*WOBBLE_HZ) for _ in range(WOBBLE_PARTS))
    ]
    drift = [(rng.uniform(*DRIFT_HZ), DRIFT_SHARE)]
    return [(hz, rng.uniform(0, 2 * math.pi), weight) for hz, weight in wobble + drift]


def _dips(seed: int, seconds: float) -> float:
    window = int(seconds // DIP_WINDOW_SECONDS)
    total = 0.0
    for number in range(window - 1, window + 2):
        rng = random.Random(f"{seed}:dip:{number}")
        if rng.random() < DIP_CHANCE:
            centre = (number + rng.random()) * DIP_WINDOW_SECONDS
            depth = DIP_SHARE * rng.uniform(0.5, 1)
            total -= depth * math.exp(-(((seconds - centre) / DIP_SECONDS) ** 2))
    return total


def _gain(seed: int, seconds: float, strength: float) -> float:
    swing = sum(
        weight * math.sin(2 * math.pi * hz * seconds + phase)
        for hz, phase, weight in _waves(seed)
    )
    swing = max(-SWING_LIMIT, min(SWING_LIMIT, swing + _dips(seed, seconds)))
    return 1 + swing * strength * PEAK_GAIN_AT_FULL_STRENGTH


def _gain_filter(
    on: Canvas, strength: float | list[Key], seed: int, frames: range
) -> str:
    strength_on = on_frames(strength, on.fps, UNIT)
    if not any(strength_on(frame) > 0 for frame in frames):
        return ""
    name = f"colorchannelmixer@{on.instance}"
    script = sendcmd_script(
        frames,
        on.fps,
        name,
        lambda frame: dict.fromkeys(
            GAIN_OPTIONS, _gain(seed, frame / on.fps, strength_on(frame))
        ),
    )
    first = _gain(seed, frames.start / on.fps, strength_on(frames.start))
    start = ":".join(f"{option}={first:.6f}" for option in GAIN_OPTIONS)
    return f"sendcmd=c='{script}',{name}={start}:{enabled_on(frames, on.fps)}"


def _mark_layer(
    on: Canvas,
    amount: float | list[Key],
    name: str,
    draw: film.Alpha,
    seed: int,
    colour: str,
) -> list[tuple[Path, str, str]]:
    covered = covered_frames(on)
    amount_on = on_frames(amount, on.fps, UNIT)
    amounts = [amount_on(frame) for frame in covered]
    if not any(amounts):
        return []
    size = (on.width, on.height)
    made = film.layer(name, draw, seed, amounts, covered.start, size, on.fps, on.cache)
    return [(made, name, coloured_on_reel(on, name, colour))]


@effect(
    examples=[
        {"strength": 0.5},
        {"strength": 0.3, "dust": 0.5, "scratches": 0.4, "seed": 2},
    ],
    version=4,
    by_reel_frame=True,
)
def flicker(
    on: Canvas,
    strength: Annotated[
        KeyedFraction,
        Field(
            description="How far the brightness wobbles up and down, a few times a second. 0 is none. Near 1 it flashes and can be hard on the eyes."
        ),
    ] = 0.5,
    dust: Annotated[
        KeyedFraction,
        Field(
            description="Dark specks and a few short hairs, a different number on every frame, with now and then a blotch. 0 is none."
        ),
    ] = 0,
    scratches: Annotated[
        KeyedFraction,
        Field(
            description="Thin light lines from the top of the picture to the bottom, patchy and faint, that each stay about one place for half a second to a few seconds. 0 is none."
        ),
    ] = 0,
    seed: Annotated[
        int, Field(ge=0, description="The same seed, the same flicker.")
    ] = 0,
) -> str:
    """Old-film flicker: the brightness wobbles smoothly, with dust and scratches if asked. Pair it with grain and a black and white tone."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    gain = _gain_filter(on, strength, seed, shown)
    marks = _mark_layer(on, dust, "dust", film.dust_alpha, seed, "black")
    marks += _mark_layer(on, scratches, "scratches", film.scratch_alpha, seed, "white")
    if marks:
        return f"{gain + ',' if gain else ''}{layers_over_shot(on, marks)}"
    return gain or "null"
