from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from pocketmagpie.layers import cached_layer
from pocketmagpie.layers.cells import (
    MARGIN_CELLS,
    Grid,
    Plane,
    Wanted,
    as_levels,
    cells_of,
    grid_of,
    in_step,
    shown_planes,
)
from pocketmagpie.transitions.base import Window, find

__all__ = [
    "MARGIN_CELLS",
    "Grid",
    "Plane",
    "Wanted",
    "in_step",
    "planes",
    "progress",
]

PLANES_VERSION = 1

type DrawLevels = Callable[[Grid, int], Sequence[Plane]]


def progress(on: Window, frame: int) -> float:
    return frame / max(1, on.frames - 1)


def _saved(
    on: Window, name: str, made_from: list[Any], count: int, draw: DrawLevels
) -> Path:
    cells = cells_of(on)
    size = [on.width, on.height, on.fps, on.frames]
    wanted = [PLANES_VERSION, name, find(name).version, size, made_from]
    grid = grid_of(cells)
    stack = (cells.columns, cells.rows * count)
    frames = (as_levels(draw(grid, frame)) for frame in range(on.frames))
    return cached_layer(
        name, wanted, frames, stack, on.fps, on.cache / "mattes", "gray16le"
    )


def planes(
    on: Window,
    name: str,
    made_from: list[Any],
    wanted: Sequence[Wanted],
    draw: DrawLevels,
) -> list[str]:
    return shown_planes(on, _saved(on, name, made_from, len(wanted), draw), wanted)
