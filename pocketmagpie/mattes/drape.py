import math
from typing import Literal

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.song import Time
from pocketmagpie.state import State

DEFAULT_GAP = 0.006
# Chosen by eye on 720x1280 travel footage at 30 fps: the noise of a cut-out's edge no
# longer shakes the line, and it still keeps up with a head that turns.
STEADY_SECONDS = 1.6 / 30
ROUNDING_WIDTH_PART = 1.5
SIGMAS_KEPT = 4

Side = Literal["top", "bottom", "left", "right"]
SIDES: dict[str, tuple[Side, Side]] = {
    "level": ("top", "bottom"),
    "upright": ("left", "right"),
}


class Over(State):
    inset: int = Field(
        ge=1,
        description="The number of another inset of the edit, as pmag build lists "
        "them, whose matte is subject.",
    )
    side: Side | None = Field(
        default=None,
        description="Which side of the cut-out the line passes: top (if left out) "
        "or bottom for a level line, left (if left out) or right for an upright one.",
    )
    gap: float = Field(
        default=DEFAULT_GAP,
        ge=0,
        le=0.2,
        description="The distance between the cut-out and the line, a part of the "
        "frame's height.",
    )
    until: Time | None = Field(
        default=None,
        exclude_if=lambda until: until is None,
        description="The reel time or beat when the line lets go of the cut-out and "
        "comes to rest within settle. Left out: it lies on it as long as it shows.",
    )


def checked_side(side: str | None, line: str) -> str:
    if side is None:
        return SIDES[line][0]
    if side not in SIDES[line]:
        raise ValueError(
            f"side {side} is not a side of a {line} line. Fix: give "
            f"{' or '.join(SIDES[line])}, or leave side out"
        )
    return side


def _before_the_line(side: str) -> bool:
    return side == SIDES["level"][0] or side == SIDES["upright"][0]


def outermost(
    cut_out: NDArray[np.bool_] | None, side: str, along: int, across: int
) -> NDArray[np.float32]:
    before = _before_the_line(side)
    nowhere = np.full(along, np.nan, np.float32)
    if cut_out is None:
        return nowhere
    by_place = cut_out if side in SIDES["level"] else cut_out.T
    assert by_place.shape == (across, along)
    if before:
        found = by_place.argmax(axis=0)
    else:
        found = across - by_place[::-1].argmax(axis=0)
    return np.where(by_place.any(axis=0), found, nowhere).astype(np.float32)


def beyond_rest(
    edges: NDArray[np.float32], rests: NDArray[np.float32], side: str, gap: float
) -> NDArray[np.float32]:
    sign = -1 if _before_the_line(side) else 1
    past = sign * (edges - rests[:, None]) + gap
    return np.asarray(np.nan_to_num(np.maximum(past, 0)), np.float32)


def steadied(values: NDArray[np.float32], fps: float) -> NDArray[np.float32]:
    sigma = STEADY_SECONDS * fps
    reach = 2 * math.ceil(SIGMAS_KEPT * sigma) + 1
    return np.asarray(cv2.GaussianBlur(values, (1, reach), 0, sigmaY=sigma), np.float32)


def _widened(beyond: NDArray[np.float32], pixels: float) -> NDArray[np.float32]:
    reach = 2 * math.ceil(pixels) + 1
    return np.asarray(cv2.dilate(beyond[None], np.ones((1, reach), np.uint8))[0])


def _hull(heights: NDArray[np.float32]) -> NDArray[np.float32]:
    corners: list[tuple[int, float]] = []
    for x, y in enumerate(heights.tolist()):
        while len(corners) > 1:
            (first_x, first_y), (last_x, last_y) = corners[-2:]
            turn = (last_x - first_x) * (y - first_y)
            if turn < (last_y - first_y) * (x - first_x):
                break
            corners.pop()
        corners.append((x, y))
    across, up = zip(*corners, strict=True)
    return np.asarray(np.interp(np.arange(len(heights)), across, up), np.float32)


def draped(
    beyond: NDArray[np.float32], side: str, gap: float, sigma: float
) -> NDArray[np.float32]:
    wide = _widened(beyond, gap + ROUNDING_WIDTH_PART * sigma)
    on_boundaries = np.zeros(len(wide) + 1, np.float32)
    on_boundaries[1:-1] = np.maximum(wide[:-1], wide[1:])
    sign = -1 if _before_the_line(side) else 1
    return sign * _hull(on_boundaries)
