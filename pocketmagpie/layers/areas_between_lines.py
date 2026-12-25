import math
from itertools import pairwise
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers.planes import MARGIN_CELLS, Grid, Plane

Pixels = NDArray[np.float64]
Field = NDArray[np.float32]

SUBPIXEL_BITS = 4
FAR_IN_FRAME_DIAGONALS = 8
ARC_STEP = math.radians(10)


class Frame(NamedTuple):
    width: int
    height: int
    centre: tuple[float, float]

    @property
    def diagonal(self) -> float:
        return math.hypot(self.width, self.height)

    def angle_of(self, point: Pixels) -> float:
        across, down = point - self.centre
        return math.atan2(down, across)


class NearLine(NamedTuple):
    cells: NDArray[np.intp]
    distance: Field
    along: Field
    length: float


def cell_size(grid: Grid) -> float:
    return float(grid.x[0, 1] - grid.x[0, 0])


def _as_cells(points: Pixels, grid: Grid) -> NDArray[np.int32]:
    cells = points / cell_size(grid) + MARGIN_CELLS - 0.5
    return np.round(cells * (1 << SUBPIXEL_BITS)).astype(np.int32)


def filled(points: Pixels, grid: Grid, soft_pixels: float) -> Field:
    mask = np.zeros(grid.x.shape, np.uint8)
    cv2.fillPoly(mask, [_as_cells(points, grid)], (255,), cv2.LINE_AA, SUBPIXEL_BITS)
    soft = np.asarray(mask, np.float32) / 255
    sigma = soft_pixels / cell_size(grid)
    return np.asarray(cv2.GaussianBlur(soft, (0, 0), max(sigma, 0.3)), np.float32)


def sorted_clockwise(lines: list[Pixels], frame: Frame) -> list[Pixels]:
    start = frame.angle_of(lines[0][-1])
    return sorted(
        lines, key=lambda line: (frame.angle_of(line[-1]) - start) % (2 * math.pi)
    )


def _carried_off_the_frame(line: Pixels, frame: Frame) -> Pixels:
    back = np.hypot(*(line - line[-1]).T)
    from_ = line[np.flatnonzero(back >= 0.05 * frame.height)[-1:]]
    start = from_[0] if len(from_) else line[0]
    heading = line[-1] - start
    heading /= max(float(np.hypot(*heading)), 1e-9)
    beyond: Pixels = line[-1] + heading * 2 * frame.diagonal
    x, y = line[-1]
    if 0 <= x <= frame.width and 0 <= y <= frame.height:
        return np.vstack([line, beyond])
    return line


def _wrapped(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _area_outline(one: Pixels, other: Pixels, frame: Frame) -> Pixels:
    carried_one, carried_other = (
        _carried_off_the_frame(line, frame) for line in (one, other)
    )
    ends = [frame.angle_of(line[-1]) for line in (one, other)]
    carried = [frame.angle_of(line[-1]) for line in (carried_one, carried_other)]
    bends = [_wrapped(late - early) for late, early in zip(carried, ends, strict=True)]
    sweep = (ends[1] - ends[0]) % (2 * math.pi) + bends[1] - bends[0]
    angles = carried[0] + np.linspace(
        0, sweep, max(2, math.ceil(abs(sweep) / ARC_STEP) + 1)
    )
    far = FAR_IN_FRAME_DIAGONALS * frame.diagonal
    arc = np.column_stack([np.cos(angles), np.sin(angles)]) * far + frame.centre
    return np.vstack([frame.centre, carried_one, arc, carried_other[::-1]])


def areas(
    lines: list[Pixels], frame: Frame, grid: Grid, soft_pixels: float
) -> list[Field]:
    masks = np.array(
        [
            filled(_area_outline(one, other, frame), grid, soft_pixels)
            for one, other in pairwise([*lines, lines[0]])
        ]
    )
    total = masks.sum(axis=0)
    if (bare := total < 0.01).any():
        spread = np.array(
            [cv2.GaussianBlur(each, (0, 0), 8) for each in masks], np.float32
        )
        masks[:, bare] = spread[:, bare] + 1e-6
        total = masks.sum(axis=0)
    return list(masks / total)


def near(line: Pixels, grid: Grid, reach: float) -> NearLine:
    distance = np.full(grid.x.shape, np.inf, np.float32)
    along = np.zeros(grid.x.shape, np.float32)
    cell = cell_size(grid)
    left, top = grid.x[0, 0], grid.y[0, 0]
    rows, columns = grid.x.shape
    travelled = 0.0
    for start, stop in pairwise(line):
        step = stop - start
        length = float(np.hypot(*step))
        low, high = np.minimum(start, stop) - reach, np.maximum(start, stop) + reach
        first_column, first_row = (
            max(0, int((low[axis] - (left, top)[axis]) / cell)) for axis in (0, 1)
        )
        past_column, past_row = (
            min(size, max(0, int((high[axis] - (left, top)[axis]) / cell) + 2))
            for axis, size in ((0, columns), (1, rows))
        )
        box = slice(first_row, past_row), slice(first_column, past_column)
        across, down = grid.x[box] - start[0], grid.y[box] - start[1]
        share = np.clip((across * step[0] + down * step[1]) / length**2, 0, 1)
        away = np.hypot(across - share * step[0], down - share * step[1])
        closer = away < distance[box]
        distance[box] = np.where(closer, away, distance[box])
        along[box] = np.where(closer, travelled + share * length, along[box])
        travelled += length
    cells = np.flatnonzero(distance < reach)
    return NearLine(cells, distance.ravel()[cells], along.ravel()[cells], travelled)


def farthest(mask: Field, radius: Plane, frame: Frame, grid: Grid) -> float:
    in_frame = (
        (grid.x >= 0)
        & (grid.x <= frame.width)
        & (grid.y >= 0)
        & (grid.y <= frame.height)
    )
    covered = radius[in_frame & (mask > 0.001)]
    return float(covered.max()) if covered.size else 0.0


def zoom_that_clears(mask: Field, frame: Frame, grid: Grid) -> float:
    cell = cell_size(grid)
    in_frame = (
        (grid.x >= 0)
        & (grid.x <= frame.width)
        & (grid.y >= 0)
        & (grid.y <= frame.height)
    )
    covered = in_frame & (mask > 0.001)
    if not covered.any():
        return 1.0
    needed = []
    for offsets, centre, size in (
        (grid.x[covered], frame.centre[0], frame.width),
        (grid.y[covered], frame.centre[1], frame.height),
    ):
        offset = offsets - centre
        reach = np.where(offset < 0, centre, size - centre) + cell
        away = np.abs(offset) - cell
        needed.append(
            np.divide(reach, away, out=np.full_like(away, np.inf), where=away > 0)
        )
    return float(np.minimum(*needed).max())
