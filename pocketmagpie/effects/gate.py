from pathlib import Path
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    Fraction,
    KeyedColour,
    KeyedFraction,
    Moving,
    coloured_on_reel,
    covered_frames,
    effect,
    layer_over_shot,
    looped_still,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Keyed, on_frames
from pocketmagpie.layers import cached_layer, drawn_once_while_held

RATIO = Keyed(0.2, 5)
SCALE = Keyed(0.05, 1)
MASK_VERSION = 1

RATIO_HELP = (
    "Width over height of the window. The window is the largest "
    "of this ratio that fits the frame, times scale."
)
SCALE_HELP = "Size of the window, as a part of the largest that fits."
PAIR_HELP = (
    "Above 0 there are two windows side by side, as through binoculars: the part of "
    "a window's width that their centres are apart. The open part is both together."
)
CentreX = Annotated[
    Fraction, Field(description="Centre of the window, from the left edge.")
]
CentreY = Annotated[
    Fraction, Field(description="Centre of the window, from the top edge.")
]
Rounding = Annotated[
    Fraction,
    Field(description="Corner radius, as a part of half the window's shorter side."),
]


class Window(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float
    corner: float
    soft_edge: float
    opacity: float


def _past_the_border_if_on_it(
    low: float, high: float, length: int, by: float, keeps_what_runs_off: bool
) -> tuple[float, float]:
    at_start = abs(low) < 0.5 if keeps_what_runs_off else low < 0.5
    at_end = abs(high - length) < 0.5 if keeps_what_runs_off else high > length - 0.5
    return -by if at_start else low, length + by if at_end else high


def gate_window(
    size: tuple[int, int],
    ratio: float,
    scale: float,
    place: tuple[float, float],
    rounding: float,
    softness: float,
    opacity: float,
    keeps_what_runs_off: bool,
) -> Window:
    width, height = size
    wide = min(width, ratio * height) * scale
    tall = min(height, width / ratio) * scale
    soft_edge = max(1.0, softness * height)
    left = place[0] * width - wide / 2
    top = place[1] * height - tall / 2
    corner = rounding * min(wide, tall) / 2
    left, right = _past_the_border_if_on_it(
        left, left + wide, width, soft_edge / 2, keeps_what_runs_off
    )
    top, bottom = _past_the_border_if_on_it(
        top, top + tall, height, soft_edge / 2, keeps_what_runs_off
    )
    return Window(left, top, right, bottom, corner, soft_edge, opacity)


def _outside_by(length: int, low: float, high: float, corner: float) -> np.ndarray:
    centres = np.arange(length, dtype=np.float32) + 0.5
    beyond = np.abs(centres - (low + high) / 2) - (high - low) / 2 + corner
    return np.asarray(beyond, np.float32)


def _open_share(distance: np.ndarray, soft_edge: float) -> np.ndarray:
    return np.clip(0.5 - distance / soft_edge, 0, 1)


Opening = Window | tuple[Window, Window]


def gate_opening(
    size: tuple[int, int],
    ratio: float,
    scale: float,
    place: tuple[float, float],
    rounding: float,
    softness: float,
    opacity: float,
    pair: float,
) -> Opening:
    def at(x: float) -> Window:
        where = (x, place[1])
        return gate_window(
            size, ratio, scale, where, rounding, softness, opacity, bool(pair)
        )

    if not pair:
        return at(place[0])
    wide = min(size[0], ratio * size[1]) * scale
    apart = pair * wide / 2 / size[0]
    return at(place[0] - apart), at(place[0] + apart)


def gate_mask(opening: Opening, size: tuple[int, int]) -> np.ndarray:
    if isinstance(opening, Window):
        return _window_mask(opening, size)
    first, second = (_window_mask(window, size) for window in opening)
    both: np.ndarray = np.minimum(first, second)
    return both


def _window_mask(window: Window, size: tuple[int, int]) -> np.ndarray:
    width, height = size
    across = _outside_by(width, window.left, window.right, window.corner)
    down = _outside_by(height, window.top, window.bottom, window.corner)

    def covered(distance: np.ndarray) -> np.ndarray:
        shown = (1 - _open_share(distance, window.soft_edge)) * window.opacity
        return np.rint(shown * 255).astype(np.uint8)

    mask: np.ndarray = np.maximum.outer(
        covered(down - window.corner), covered(across - window.corner)
    )
    rows, columns = np.flatnonzero(down > 0), np.flatnonzero(across > 0)
    round_parts = np.hypot.outer(down[rows], across[columns]) - window.corner
    mask[np.ix_(rows, columns)] = covered(round_parts)
    return mask


def window_matte(
    name: str, opening: Opening, size: tuple[int, int], fps: float, cache: Path
) -> str:
    made = cached_layer(
        name,
        [opening, size, fps, MASK_VERSION],
        [(255 - gate_mask(opening, size)).tobytes()],
        size,
        fps,
        cache,
    )
    return f"{colour.picture_filter(made)},{looped_still(fps)},format=gray"


@effect(
    examples=[
        {"ratio": 1.85, "scale": 0.5, "round": 0.1},
        {"ratio": 1.33, "round": 0.12, "softness": 0.004},
        {"ratio": 1, "scale": 0.45, "round": 1, "pair": 0.6, "softness": 0.01},
        {"ratio": [{"at": 0, "value": 1.78}, {"at": 0.5, "value": 2.39}]},
    ],
    draws=True,
)
def gate(
    on: Canvas,
    ratio: Annotated[Moving, RATIO, Field(description=RATIO_HELP)] = 1.85,
    scale: Annotated[Moving, SCALE, Field(description=SCALE_HELP)] = 1,
    x: CentreX = 0.5,
    y: CentreY = 0.5,
    round: Rounding = 0,
    softness: Annotated[
        float,
        Field(ge=0, le=0.2, description="Width of a soft edge, part of the height."),
    ] = 0,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "black",
    opacity: Annotated[
        KeyedFraction, Field(description="0 is no border, 1 is solid.")
    ] = 1,
    pair: Annotated[KeyedFraction, Field(description=PAIR_HELP)] = 0,
) -> str:
    """A border that leaves a window of any ratio open: letterbox bars, a film gate, a small window."""
    if not shown_frames(on) or opacity == 0:
        return "null"
    size = (on.width, on.height)
    ratio_on = on_frames(ratio, on.fps, RATIO)
    scale_on = on_frames(scale, on.fps, SCALE)
    opacity_on = on_frames(opacity, on.fps, UNIT)
    pair_on = on_frames(pair, on.fps, UNIT)
    windows = [
        gate_opening(
            size,
            ratio_on(frame),
            scale_on(frame),
            (x, y),
            round,
            softness,
            opacity_on(frame),
            pair_on(frame),
        )
        for frame in covered_frames(on)
    ]
    still = len(set(windows)) == 1
    drawn = windows[:1] if still else windows
    frames = drawn_once_while_held(drawn, lambda window: gate_mask(window, size))
    made_from = [drawn, size, on.fps, MASK_VERSION]
    made = cached_layer("gate", made_from, frames, size, on.fps, on.cache)
    repeats = len(windows) - 1 if still else 0
    return layer_over_shot(
        on, made, "gate", coloured_on_reel(on, "gate", colour), repeats=repeats
    )
