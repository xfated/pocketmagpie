import random
from collections.abc import Callable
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

GAIN_AT_FULL_STRENGTH = 0.45
LEAST_SHARE_OF_STRENGTH = 0.35
GAIN_OPTIONS = ["rr", "gg", "bb"]


def _gain(seed: int, frame: int, strength: float) -> float:
    rng = random.Random(f"{seed}:{frame}")
    way = rng.choice([-1, 1])
    share = LEAST_SHARE_OF_STRENGTH + (1 - LEAST_SHARE_OF_STRENGTH) * rng.random()
    return 1 + way * share * strength * GAIN_AT_FULL_STRENGTH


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
            GAIN_OPTIONS, _gain(seed, frame, strength_on(frame))
        ),
    )
    first = _gain(seed, frames.start, strength_on(frames.start))
    start = ":".join(f"{option}={first:.6f}" for option in GAIN_OPTIONS)
    return f"sendcmd=c='{script}',{name}={start}:{enabled_on(frames, on.fps)}"


def _mark_layer(
    on: Canvas,
    amount: float | list[Key],
    make: Callable[..., Path],
    seed: int,
    label: str,
    colour: str,
) -> list[tuple[Path, str, str]]:
    covered = covered_frames(on)
    amount_on = on_frames(amount, on.fps, UNIT)
    amounts = [amount_on(frame) for frame in covered]
    if not any(amounts):
        return []
    size = (on.width, on.height)
    made = make(seed, amounts, covered.start, size, on.fps, on.cache)
    return [(made, label, coloured_on_reel(colour, on.fps))]


@effect(
    examples=[
        {"strength": 0.5},
        {"strength": 0.3, "dust": 0.5, "scratches": 0.4, "seed": 2},
    ]
)
def flicker(
    on: Canvas,
    strength: Annotated[
        KeyedFraction,
        Field(
            description="How much the brightness jumps up or down on every frame. 0 is none."
        ),
    ] = 0.5,
    dust: Annotated[
        KeyedFraction,
        Field(
            description="Dark specks and a few short hairs, new on every frame. 0 is none."
        ),
    ] = 0,
    scratches: Annotated[
        KeyedFraction,
        Field(
            description="Thin light lines, nearly upright, that each stay for some frames and drift. 0 is none."
        ),
    ] = 0,
    seed: Annotated[
        int, Field(ge=0, description="The same seed, the same flicker.")
    ] = 0,
) -> str:
    """Old-film flicker: the brightness jumps on every frame, with dust and scratches if asked. Pair it with grain and a black and white tone."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    gain = _gain_filter(on, strength, seed, shown)
    marks = _mark_layer(on, dust, film.dust_layer, seed, "dust", "black")
    marks += _mark_layer(on, scratches, film.scratch_layer, seed, "scratches", "white")
    if marks:
        return f"{gain + ',' if gain else ''}{layers_over_shot(on, marks)}"
    return gain or "null"
