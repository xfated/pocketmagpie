from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import colour
from pocketmagpie.effects.base import FINE_TIME_BASE, GRAY_TO_RGB, Canvas
from pocketmagpie.layers.noise import DEEPEST

if TYPE_CHECKING:
    from pocketmagpie.transitions.base import Window

ROWS = 640
MARGIN_CELLS = 2

Plane = NDArray[np.float64]


class Grid(NamedTuple):
    x: Plane
    y: Plane


class Cells(NamedTuple):
    pixels: int
    columns: int
    rows: int


class Wanted(NamedTuple):
    plane: str
    times: int = 1
    then: str = f"format=gray,{GRAY_TO_RGB}"


def cells_of(on: "Window | Canvas") -> Cells:
    pixels = max(1, round(on.height / ROWS))
    columns, rows = (
        -(-side // pixels) + 2 * MARGIN_CELLS for side in (on.width, on.height)
    )
    return Cells(pixels, columns, rows)


def grid_of(cells: Cells) -> Grid:
    down, across = np.mgrid[0 : cells.rows, 0 : cells.columns].astype(float)
    x, y = ((at + 0.5 - MARGIN_CELLS) * cells.pixels for at in (across, down))
    return Grid(x, y)


def as_levels(planes: Sequence[Plane]) -> bytes:
    stacked = np.concatenate(list(planes))
    whole: NDArray[np.uint16] = np.round(np.clip(stacked, 0, DEEPEST)).astype("<u2")
    return whole.tobytes()


def in_step(on: "Window | Canvas") -> str:
    # The filters pair frames by time, and the file's own clock counts whole milliseconds.
    return f"{FINE_TIME_BASE},setpts=N/({on.fps:.6f}*TB)"


def _enlarged(number: int, cells: Cells, on: "Window | Canvas", times: int) -> str:
    each = cells.pixels * times
    margin = MARGIN_CELLS * each
    return (
        f"crop=iw:{cells.rows}:0:{number * cells.rows},"
        f"scale={cells.columns * each}:{cells.rows * each}:flags=bilinear,"
        f"crop={on.width * times}:{on.height * times}:{margin}:{margin}"
    )


def shown_planes(
    on: "Window | Canvas", saved: Path, wanted: Sequence[Wanted]
) -> list[str]:
    cells = cells_of(on)
    split = "".join(f"[{each.plane}_cells]" for each in wanted)
    return [
        (
            f"{colour.movie_filter(saved)},format=gray16le,{in_step(on)},"
            f"split={len(wanted)}{split}"
        ),
        *(
            f"[{each.plane}_cells]{_enlarged(number, cells, on, each.times)},"
            f"{each.then}[{each.plane}]"
            for number, each in enumerate(wanted)
        ),
    ]
