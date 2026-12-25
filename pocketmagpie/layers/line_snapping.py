from itertools import pairwise
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

type FramePoint = tuple[float, float]
Pixels = NDArray[np.float64]
Grey = NDArray[np.uint8]

# Tuned on photos of seams and roof bars read at this height, so that the same
# line is found in a draft and in a final render.
READING_HEIGHT = 1280
BLUR_PIXELS = 1.2
STEP_PIXELS = 4
REACH_PIXELS = 15
LINE_HALF_WIDTHS = (4, 9)
COST_PER_PIXEL_AWAY = 0.15
COST_PER_PIXEL_OF_TURN = 20.0
SMOOTH_OVER_STEPS = 2.0
# Faint seams on a balloon's cloth read 4 to 5 levels and 1.5 to 3 times what grain and
# wrinkles beside them do. Grain alone reads the same everywhere.
CLEAR_MEAN_LEVELS = 3.5
CLEAR_OVER_BESIDE = 1.6
BESIDE_PIXELS = (-45, -30, 30, 45)
SECOND_LOWEST = 1
CLEAR_POINT_LEVELS = 3.0
CLEAR_SHARE_OF_POINTS = 0.5


def _spline_piece(four: Pixels, count: int) -> Pixels:
    before, start, stop, after = four
    along = np.linspace(0, 1, count, endpoint=False)[:, None]
    piece: Pixels = 0.5 * (
        2 * start
        + (stop - before) * along
        + (2 * before - 5 * start + 4 * stop - after) * along**2
        + (3 * start - before - 3 * stop + after) * along**3
    )
    return piece


def curve_through(points: Pixels, step: float) -> Pixels:
    apart = np.hypot(*np.diff(points, axis=0).T) > 1e-9
    points = points[np.concatenate(([True], apart))]
    if len(points) < 2:
        return points
    first, last = 2 * points[0] - points[1], 2 * points[-1] - points[-2]
    ends = np.vstack([first, points, last])
    pieces = [
        _spline_piece(
            ends[number : number + 4],
            max(1, int(np.ceil(np.linalg.norm(stop - start) / step))),
        )
        for number, (start, stop) in enumerate(pairwise(points))
    ]
    return np.vstack([*pieces, points[-1:]])


def _sampled(picture: NDArray[np.float32], at: Pixels) -> Pixels:
    across, down = (at[..., axis].astype(np.float32) for axis in (0, 1))
    read = cv2.remap(
        picture, across, down, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    return np.asarray(read, float)


def _line_strengths(levels: Pixels) -> tuple[Pixels, Pixels]:
    widest = max(LINE_HALF_WIDTHS)
    middle = levels[:, widest:-widest]
    dark, bright = np.zeros_like(middle), np.zeros_like(middle)
    for half in LINE_HALF_WIDTHS:
        one = levels[:, widest - half : levels.shape[1] - widest - half]
        other = levels[:, widest + half : levels.shape[1] - widest + half]
        dark = np.maximum(dark, np.minimum(one, other) - middle)
        bright = np.maximum(bright, middle - np.maximum(one, other))
    return dark, bright


def _cheapest_path(cost: Pixels) -> NDArray[np.intp]:
    rows, columns = cost.shape
    total = cost[0].copy()
    came_from = np.zeros((rows, columns), np.intp)
    index = np.arange(columns)
    for row in range(1, rows):
        turned = np.stack(
            [
                np.r_[np.inf, total[:-1] + COST_PER_PIXEL_OF_TURN],
                total,
                np.r_[total[1:] + COST_PER_PIXEL_OF_TURN, np.inf],
            ]
        )
        chosen = turned.argmin(axis=0)
        came_from[row] = index + chosen - 1
        total = cost[row] + turned[chosen, index]
    path = np.zeros(rows, np.intp)
    path[-1] = total.argmin()
    for row in range(rows - 1, 0, -1):
        path[row - 1] = came_from[row, path[row]]
    return path


def _smoothed(values: Pixels) -> Pixels:
    reach = round(3 * SMOOTH_OVER_STEPS)
    weights = np.exp(-0.5 * (np.arange(-reach, reach + 1) / SMOOTH_OVER_STEPS) ** 2)
    padded = np.pad(values, reach, mode="edge")
    smoothed: Pixels = np.convolve(padded, weights / weights.sum(), mode="valid")
    return smoothed


class _Path(NamedTuple):
    offsets: Pixels
    strength: Pixels


def _best_paths(
    picture: NDArray[np.float32], along: Pixels, sideways: Pixels, shifted_by: int
) -> list[_Path]:
    wide = REACH_PIXELS + max(LINE_HALF_WIDTHS)
    offsets = np.arange(-wide, wide + 1) + shifted_by
    at = along[:, None] + sideways[:, None] * offsets[None, :, None]
    height, width = picture.shape
    inside = ((along >= 0) & (along <= (width, height))).all(axis=1)
    reach = np.arange(-REACH_PIXELS, REACH_PIXELS + 1)
    paths = []
    for strength in _line_strengths(_sampled(picture, at)):
        strength = strength * inside[:, None]
        path = _cheapest_path(COST_PER_PIXEL_AWAY * np.abs(reach) - strength)
        found = strength[np.arange(len(along)), path][inside]
        paths.append(_Path(reach[path].astype(float), found))
    return paths


def _sideways_onto_the_line(
    picture: NDArray[np.float32], along: Pixels
) -> Pixels | None:
    tangent = np.gradient(along, axis=0)
    tangent /= np.maximum(np.hypot(*tangent.T), 1e-9)[:, None]
    sideways = np.column_stack([-tangent[:, 1], tangent[:, 0]])
    height, width = picture.shape
    if not ((along >= 0) & (along <= (width, height))).all(axis=1).any():
        return None
    beside = [_best_paths(picture, along, sideways, by) for by in BESIDE_PIXELS]
    best: tuple[float, Pixels] | None = None
    for polarity, path in enumerate(_best_paths(picture, along, sideways, 0)):
        mean = float(path.strength.mean())
        noise = sorted(each[polarity].strength.mean() for each in beside)
        clear = (
            mean >= CLEAR_MEAN_LEVELS
            and mean >= CLEAR_OVER_BESIDE * noise[SECOND_LOWEST]
            and (path.strength > CLEAR_POINT_LEVELS).mean() >= CLEAR_SHARE_OF_POINTS
        )
        if clear and (best is None or mean > best[0]):
            best = mean, _smoothed(path.offsets)
    if best is None:
        return None
    moved: Pixels = along + sideways * best[1][:, None]
    return moved


def snapped_to_lines(
    grey: Grey, lines: list[list[FramePoint]]
) -> list[list[FramePoint]]:
    height, width = grey.shape
    size = (max(2, round(width * READING_HEIGHT / height)), READING_HEIGHT)
    shrinking = height > READING_HEIGHT
    read = cv2.resize(
        grey.astype(np.float32),
        size,
        interpolation=cv2.INTER_AREA if shrinking else cv2.INTER_CUBIC,
    )
    picture = np.asarray(cv2.GaussianBlur(read, (0, 0), BLUR_PIXELS), np.float32)
    scale = np.array(size, float)

    def snapped(line: list[FramePoint]) -> list[FramePoint]:
        along = curve_through(np.array(line) * scale - 0.5, STEP_PIXELS)
        moved = _sideways_onto_the_line(picture, along) if len(along) > 1 else None
        if moved is None:
            return line
        return [(float(x), float(y)) for x, y in (moved + 0.5) / scale]

    return [snapped(line) for line in lines]
