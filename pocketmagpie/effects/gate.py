from collections.abc import Iterator
from pathlib import Path
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    Fraction,
    KeyedColour,
    KeyedFraction,
    covered_frames,
    effect,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.effects.shape import coloured_on_reel
from pocketmagpie.keys import UNIT, Key, Keyed, on_frames
from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_gray_frames

RATIO = Keyed(0.2, 5)
SCALE = Keyed(0.05, 1)
MASK_VERSION = 1


class Window(NamedTuple):
    left: float
    top: float
    right: float
    bottom: float
    corner: float
    soft_edge: float
    opacity: float


def _past_the_border_if_on_it(
    low: float, high: float, length: int, by: float
) -> tuple[float, float]:
    return (
        -by if low < 0.5 else low,
        length + by if high > length - 0.5 else high,
    )


def _window(
    size: tuple[int, int],
    ratio: float,
    scale: float,
    place: tuple[float, float],
    rounding: float,
    softness: float,
    opacity: float,
) -> Window:
    width, height = size
    wide = min(width, ratio * height) * scale
    tall = min(height, width / ratio) * scale
    soft_edge = max(1.0, softness * height)
    left = place[0] * width - wide / 2
    top = place[1] * height - tall / 2
    corner = rounding * min(wide, tall) / 2
    left, right = _past_the_border_if_on_it(left, left + wide, width, soft_edge / 2)
    top, bottom = _past_the_border_if_on_it(top, top + tall, height, soft_edge / 2)
    return Window(left, top, right, bottom, corner, soft_edge, opacity)


def _outside_by(length: int, low: float, high: float, corner: float) -> np.ndarray:
    centres = np.arange(length, dtype=np.float32) + 0.5
    beyond = np.abs(centres - (low + high) / 2) - (high - low) / 2 + corner
    return np.asarray(beyond, np.float32)


def _open_share(distance: np.ndarray, soft_edge: float) -> np.ndarray:
    return np.clip(0.5 - distance / soft_edge, 0, 1)


def _mask(window: Window, size: tuple[int, int]) -> np.ndarray:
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


def _frames(windows: list[Window], size: tuple[int, int]) -> Iterator[bytes]:
    before: tuple[Window, bytes] | None = None
    for window in windows:
        if before is None or before[0] != window:
            before = (window, _mask(window, size).tobytes())
        yield before[1]


def _drawn(
    windows: list[Window], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    made = short_fingerprint([windows, size, fps, MASK_VERSION], 24)
    output = cache / f"gate-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    cache.mkdir(parents=True, exist_ok=True)
    encode_gray_frames(_frames(windows, size), size, fps, output)
    return output


@effect(
    examples=[
        {"ratio": 1.85, "scale": 0.8, "round": 0.1},
        {"ratio": 1.33, "round": 0.12, "softness": 0.004},
        {"ratio": [{"at": 0, "value": 1.78}, {"at": 0.5, "value": 2.39}]},
    ]
)
def gate(
    on: Canvas,
    ratio: Annotated[
        float | list[Key],
        RATIO,
        Field(
            description="Width over height of the window. The window is the largest "
            "of this ratio that fits the frame, times scale."
        ),
    ] = 1.85,
    scale: Annotated[
        float | list[Key],
        SCALE,
        Field(description="Size of the window, as a part of the largest that fits."),
    ] = 1,
    x: Annotated[
        Fraction, Field(description="Centre of the window, from the left edge.")
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="Centre of the window, from the top edge.")
    ] = 0.5,
    round: Annotated[
        Fraction,
        Field(
            description="Corner radius, as a part of half the window's shorter side."
        ),
    ] = 0,
    softness: Annotated[
        float,
        Field(ge=0, le=0.2, description="Width of a soft edge, part of the height."),
    ] = 0,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "black",
    opacity: Annotated[
        KeyedFraction, Field(description="0 is no border, 1 is solid.")
    ] = 1,
) -> str:
    """A border that leaves a window of any ratio open: letterbox bars, a film gate, a small window."""
    if not shown_frames(on) or opacity == 0:
        return "null"
    size = (on.width, on.height)
    ratio_on = on_frames(ratio, on.fps, RATIO)
    scale_on = on_frames(scale, on.fps, SCALE)
    opacity_on = on_frames(opacity, on.fps, UNIT)
    windows = [
        _window(
            size,
            ratio_on(frame),
            scale_on(frame),
            (x, y),
            round,
            softness,
            opacity_on(frame),
        )
        for frame in covered_frames(on)
    ]
    still = len(set(windows)) == 1
    made = _drawn(windows[:1] if still else windows, size, on.fps, on.cache)
    repeats = len(windows) - 1 if still else 0
    return layer_over_shot(
        on, made, "gate", coloured_on_reel(colour, on.fps), repeats=repeats
    )
