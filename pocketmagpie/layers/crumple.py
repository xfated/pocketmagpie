import math
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import unit

# Lengths are parts of the frame's height, so a draft and a final crumple alike. Picked by
# eye on 1080x1920 stills, until the facets read as a sheet that was balled up and opened.
FACETS = ((0.17, 0.75), (0.078, 0.75), (0.033, 0.5))
POINTS_IN_A_CELL = 1.3
HEIGHTS = 0.42
STEEPEST = 1.6
LIGHT = (-0.55, -0.8)
CREASE_SOFTNESS = 0.012
BEND, BEND_CELL = 0.0073, 0.068
LEVELS = 70.0

SUBDIVISION_SCALE = 16
FILL_BITS = 3


class _Lattice(NamedTuple):
    columns: np.ndarray
    rows: np.ndarray


def _lattice(half: tuple[int, int], cell: float) -> _Lattice:
    across, down = (math.ceil(side / cell) + 3 for side in half)
    columns, rows = np.meshgrid(np.arange(-across, across), np.arange(-down, down))
    return _Lattice(columns.ravel(), rows.ravel())


def _chance(seed: int, lattice: _Lattice, salt: int) -> np.ndarray:
    return unit(seed, lattice.columns, lattice.rows, salt)


def _triangles(points: np.ndarray) -> np.ndarray:
    low = points.min(axis=0) - 1
    wide = points.max(axis=0) - low + 2
    made = cv2.Subdiv2D((0, 0, int(wide[0]) + 1, int(wide[1]) + 1))
    placed = (points - low).astype(np.float32)
    numbers = {}
    for number, (x, y) in enumerate(placed.tolist()):
        numbers[x, y] = number
        made.insert((x, y))
    corners = [
        [numbers.get((x, y)) for x, y in zip(each[::2], each[1::2], strict=True)]
        for each in np.asarray(made.getTriangleList()).tolist()
    ]
    return np.array([each for each in corners if None not in each])


def _facets(
    half: tuple[int, int], frame_height: int, cell: float, seed: int, salt: int
) -> np.ndarray:
    spacing = cell / math.sqrt(POINTS_IN_A_CELL)
    lattice = _lattice(half, spacing * frame_height)
    jittered = np.stack(
        [
            lattice.columns + _chance(seed, lattice, salt),
            lattice.rows + _chance(seed, lattice, salt + 1),
        ],
        axis=1,
    )
    heights = (_chance(seed, lattice, salt + 2) * 2 - 1) * HEIGHTS * cell
    corners = _triangles(jittered * SUBDIVISION_SCALE)
    at = jittered[corners] * spacing
    sides = at[:, 1:] - at[:, :1]
    rises = heights[corners][:, 1:] - heights[corners][:, :1]
    area = sides[:, 0, 0] * sides[:, 1, 1] - sides[:, 0, 1] * sides[:, 1, 0]
    across = (rises[:, 0] * sides[:, 1, 1] - rises[:, 1] * sides[:, 0, 1]) / area
    down = (rises[:, 1] * sides[:, 0, 0] - rises[:, 0] * sides[:, 1, 0]) / area
    shade = np.clip(-(across * LIGHT[0] + down * LIGHT[1]), -STEEPEST, STEEPEST)
    pixels = jittered[corners] * spacing * frame_height + half
    fixed = np.rint(pixels * (1 << FILL_BITS)).astype(np.int32)
    drawn = np.zeros((2 * half[1], 2 * half[0]), np.float32)
    for triangle, level in zip(fixed, shade.tolist(), strict=True):
        cv2.fillConvexPoly(drawn, triangle, level, cv2.LINE_8, FILL_BITS)
    softness = CREASE_SOFTNESS * cell * frame_height + 0.8
    return cv2.GaussianBlur(drawn, (0, 0), softness)


def _wander(
    half: tuple[int, int], frame_height: int, seed: int, salt: int
) -> np.ndarray:
    cell = BEND_CELL * frame_height
    lattice = _lattice(half, cell)
    across = int(-lattice.columns.min())
    down = int(-lattice.rows.min())
    levels = (_chance(seed, lattice, salt) * 2 - 1).reshape(2 * down, 2 * across)
    x, y = (
        (np.arange(2 * side, dtype=np.float32) - side + 0.5) / cell + first
        for side, first in zip(half, (across, down), strict=True)
    )
    at_x, at_y = np.meshgrid(x.astype(np.float32), y.astype(np.float32))
    return cv2.remap(levels.astype(np.float32), at_x, at_y, cv2.INTER_CUBIC)


def shading(size: tuple[int, int], frame_height: int, seed: int) -> np.ndarray:
    width, height = size
    half = (width + 1) // 2, (height + 1) // 2
    total = np.zeros((2 * half[1], 2 * half[0]), np.float32)
    for number, (cell, weight) in enumerate(FACETS):
        total += weight * _facets(half, frame_height, cell, seed, 10 * number)
    y, x = np.mgrid[: 2 * half[1], : 2 * half[0]].astype(np.float32)
    bend = BEND * frame_height
    x += bend * _wander(half, frame_height, seed, 100)
    y += bend * _wander(half, frame_height, seed, 101)
    bent = cv2.remap(total, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return np.clip(bent[:height, :width] / 2, -1, 1)
