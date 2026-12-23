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
# A solid word that swaps to a shorter one is told by the letters that leave: 0.89 of
# what changed on that draft, and 0.22 where letters that invert swapped.
LEAVING_COLOUR_SHARE = 0.6
EVEN_LEVELS = 12
FOLLOWS = 0.5
SEE_THROUGH_SLOPE = 0.15
DIFFERENCE_MISFIT_LEVELS = 12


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
    varying = before.std(axis=0) >= EVEN_LEVELS
    follows = [_follows(before[:, c], after[:, c]) for c in np.flatnonzero(varying)]
    rises = [r > FOLLOWS and slope > SEE_THROUGH_SLOPE for r, slope in follows]
    if rises and all(rises):
        return Ink(kind="see_through", colour=None)
    colour = _difference_colour(before, after)
    if varying.any() and _explains_as_difference(before, after, colour):
        return Ink(kind="inverts", colour=hex_colour(colour))
    if solid := _one_colour(before, after, ONE_COLOUR_SHARE) or _one_colour(
        after, before, LEAVING_COLOUR_SHARE
    ):
        return solid
    if any(r < -FOLLOWS for r, _ in follows):
        return Ink(kind="inverts", colour=hex_colour(colour))
    if any(rises):
        return Ink(kind="see_through", colour=None)
    return None


def _follows(
    before: NDArray[np.float64], after: NDArray[np.float64]
) -> tuple[float, float]:
    across, down = before - before.mean(), after - after.mean()
    together = float((across * down).sum())
    size = float((across**2).sum()), float((down**2).sum())
    correlation = together / max((size[0] * size[1]) ** 0.5, 1e-9)
    return correlation, together / max(size[0], 1e-9)


# Drawn with difference, a letter is |colour - behind|, so in each channel the colour is
# behind + shown where the picture is darker than it, and behind - shown elsewhere.
def _difference_colour(
    before: NDArray[np.float64], after: NDArray[np.float64]
) -> NDArray[np.float64]:
    colour = []
    for behind, shown in zip(before.T, after.T, strict=True):
        candidates = np.concatenate([behind + shown, behind - shown])
        candidates = candidates[(candidates >= 0) & (candidates <= 255)]
        counts = np.bincount(candidates.astype(int), minlength=256)
        near = np.ones(2 * ONE_COLOUR_LEVELS + 1)
        most = np.convolve(counts, near)[ONE_COLOUR_LEVELS:-ONE_COLOUR_LEVELS]
        close = np.abs(candidates - most.argmax()) <= ONE_COLOUR_LEVELS
        colour.append(np.median(candidates[close]) if close.any() else 0.0)
    return np.array(colour)


def _explains_as_difference(
    before: NDArray[np.float64],
    after: NDArray[np.float64],
    colour: NDArray[np.float64],
) -> bool:
    misfit = np.median(np.abs(after - np.abs(colour - before)).max(axis=1))
    as_one_colour = np.median(np.abs(after - np.median(after, axis=0)).max(axis=1))
    return bool(misfit <= DIFFERENCE_MISFIT_LEVELS and 2 * misfit < as_one_colour)


def _one_colour(
    before: NDArray[np.float64], after: NDArray[np.float64], least_share: float
) -> Ink | None:
    bins = (after // 32) @ [64, 8, 1]
    values, counts = np.unique(bins, return_counts=True)
    found = []
    for value in values[np.argsort(-counts)][:ONE_COLOUR_TRIES]:
        common = np.median(after[bins == value], axis=0)
        same = np.abs(after - common).max(axis=1) <= ONE_COLOUR_LEVELS
        if same.mean() < least_share:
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
