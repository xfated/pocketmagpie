from typing import Literal

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.state import State

InkKind = Literal["solid", "see_through", "inverts"]

# The levels and shares were chosen on a real reel with inverting captions and a draft
# of it with solid ones.
CHANGED_A_LOT_LEVELS = 40
LEAST_LETTER_PIXELS = 50
ONE_COLOUR_LEVELS = 24
ONE_COLOUR_SHARE = 0.15
ONE_COLOUR_TRIES = 3
EVEN_LEVELS = 12
FOLLOWS = 0.5
SEE_THROUGH_SLOPE = 0.15


class Ink(State):
    kind: InkKind
    colour: str | None


def ink_of(
    behind: NDArray[np.uint8], shown: NDArray[np.uint8], rows: slice
) -> Ink | None:
    changed = cv2.absdiff(behind[rows], shown[rows]).max(axis=-1) > CHANGED_A_LOT_LEVELS
    inside = cv2.erode(changed.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    if inside.sum() < LEAST_LETTER_PIXELS:
        return None
    before, after = (
        behind[rows][inside].astype(float),
        shown[rows][inside].astype(float),
    )
    if solid := _one_colour(before, after):
        return solid
    if _spread(before) < EVEN_LEVELS:
        return None
    across = before - before.mean(axis=0)
    down = after - after.mean(axis=0)
    together = float((across * down).sum())
    sizes = float((across**2).sum()), float((down**2).sum())
    correlation = together / max((sizes[0] * sizes[1]) ** 0.5, 1e-9)
    if correlation < -FOLLOWS:
        return Ink(kind="inverts", colour=hex_colour(np.median(before + after, axis=0)))
    if correlation > FOLLOWS and together / sizes[0] > SEE_THROUGH_SLOPE:
        return Ink(kind="see_through", colour=None)
    return None


# Where one caption swaps to the next, the old letters go from their colour to the
# picture and the new ones the other way, which correlates like an inversion. So one
# colour is looked for first: letters of it, over a picture that varies.
def _one_colour(before: NDArray[np.float64], after: NDArray[np.float64]) -> Ink | None:
    bins = (after // 32) @ [64, 8, 1]
    values, counts = np.unique(bins, return_counts=True)
    found = []
    for value in values[np.argsort(-counts)][:ONE_COLOUR_TRIES]:
        common = np.median(after[bins == value], axis=0)
        same = np.abs(after - common).max(axis=1) <= ONE_COLOUR_LEVELS
        if same.mean() < ONE_COLOUR_SHARE:
            continue
        behind = _spread(before[same])
        varies = _spread(after[same]) / max(behind, 1e-9)
        if behind >= EVEN_LEVELS and varies < 0.5:
            found.append((varies, hex_colour(np.median(after[same], axis=0))))
    return Ink(kind="solid", colour=min(found)[1]) if found else None


def _spread(colours: NDArray[np.float64]) -> float:
    return float(colours.std(axis=0).mean())


def hex_colour(levels: NDArray[np.float64]) -> str:
    return "#" + "".join(f"{round(float(level)):02x}" for level in levels.clip(0, 255))
