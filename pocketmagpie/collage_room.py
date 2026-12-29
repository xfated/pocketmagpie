from collections.abc import Iterator, Sequence

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.collage import (
    SCALE,
    Cell,
    Collage,
    cell_pixels,
    ends,
    scale_of,
    turned_bounds,
)
from pocketmagpie.keys import on_frames
from pocketmagpie.state import and_joined, frame_at

# On two samples of a wall of clips: a person at 24% of the picture was turned down as too
# big, one at 7% was not.
LARGEST_SUBJECT = 0.1
# Below this it is the soft rim of the cut-out or a finger for a moment.
LEAST_COVERED = 0.005

type Mattes = NDArray[np.uint8]


def room_warnings(
    label: str, shown: Collage, mattes: Mattes, frames: Sequence[int], fps: float
) -> list[str]:
    solid = mattes > 127
    return [*_too_big(label, solid), *_behind_it(label, shown, solid, frames, fps)]


def _too_big(label: str, solid: NDArray[np.bool_]) -> Iterator[str]:
    covers = float(np.median(solid.mean(axis=(1, 2))))
    if covers > LARGEST_SUBJECT:
        yield (
            f"{label}: the object it is behind covers {covers:.0%} of the "
            "picture, which leaves little room for the cells. Fix: a shot where it is "
            f"smaller, {LARGEST_SUBJECT:.0%} at most"
        )


def _behind_it(
    label: str,
    shown: Collage,
    solid: NDArray[np.bool_],
    frames: Sequence[int],
    fps: float,
) -> Iterator[str]:
    hidden = [
        place
        for place, cell in enumerate(shown.cells, 1)
        if _most_covered(shown, cell, solid, frames, fps) > LEAST_COVERED
    ]
    if hidden:
        one = len(hidden) == 1
        run = (
            f"the box of cell {hidden[0]} runs"
            if one
            else f"the boxes of cells {and_joined(hidden)} run"
        )
        yield (
            f"{label}: {run} behind the object. Fix: move it away, make "
            "it smaller, or end the cell earlier"
        )


def _most_covered(
    shown: Collage,
    cell: Cell,
    solid: NDArray[np.bool_],
    frames: Sequence[int],
    fps: float,
) -> float:
    on_screen = range(frame_at(cell.lands, fps), frame_at(ends(shown, cell), fps))
    scale_on = on_frames(scale_of(shown, cell), fps, SCALE)
    height, width = solid.shape[1:]
    left, top, wide, high = cell_pixels(shown, cell, (width, height))
    across, down = turned_bounds(wide, high, cell.turn)
    middle_x, middle_y = shown.around[0] * width, shown.around[1] * height

    def part(low: float, length: float, middle: float, scale: float) -> slice:
        first = middle + (low - middle) * scale
        return slice(max(0, round(first)), max(0, round(first + length * scale)))

    most = 0.0
    for matte, frame in zip(solid, frames, strict=True):
        if frame in on_screen and (whole := matte.sum()):
            scale = scale_on(frame)
            rows = part(top - (down - high) / 2, down, middle_y, scale)
            columns = part(left - (across - wide) / 2, across, middle_x, scale)
            most = max(most, matte[rows, columns].sum() / whole)
    return most
