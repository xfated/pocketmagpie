import math
from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.state import Seconds, UserError

# Picked by eye on a black balloon at 720x1280, whose basket hangs on by thin strings.
OUTLINE_SMOOTHED_OF_RADIUS = 0.015
LEAST_SMOOTHED_PIXELS = 0.7

CORNER_OF_SQUARED_RADIUS = 0.5
STEADIED_OVER: Seconds = 0.05
MIDDLES_STEADIED_OVER: Seconds = 0.15
MOST_OF_THE_FRAME_EDGE = 0.25
LARGEST_ZOOM = 30.0
SPARE_PIXELS = 1.0

type Shape = NDArray[np.bool_]
type Field = NDArray[np.float32]
type Point = tuple[float, float]


class Box(NamedTuple):
    left: int
    top: int
    width: int
    height: int


class Opening(NamedTuple):
    zooms: list[float]
    fixed: list[Point]
    alphas: list[NDArray[np.uint8]]
    boxes: list[Box]


def _largest(shape: Shape) -> Shape:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(shape.astype(np.uint8))
    if count < 2:
        return np.zeros_like(shape)
    return np.asarray(labels == 1 + int(stats[1:, cv2.CC_STAT_AREA].argmax()), bool)


def _filled(shape: Shape) -> Shape:
    outlines, _ = cv2.findContours(
        shape.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )
    filled = np.zeros(shape.shape, np.uint8)
    cv2.drawContours(filled, outlines, -1, 1, cv2.FILLED)
    return filled > 0


def _inner_radius(shape: Shape) -> float:
    padded = np.pad(shape.astype(np.uint8), 1)
    return float(cv2.distanceTransform(padded, cv2.DIST_L2, 5).max())


def _distance_to_outside(shape: Shape) -> Field:
    return np.asarray(
        cv2.distanceTransform(
            shape.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        ),
        np.float32,
    )


def _eroded(shape: Shape, radius: int) -> Shape:
    return _distance_to_outside(shape) > radius


def _dilated(shape: Shape, radius: int) -> Shape:
    return _distance_to_outside(~shape) <= radius


def _without_what_hangs_on(shape: Shape, neck: float) -> Shape:
    radius = round(neck * _inner_radius(shape))
    if radius < 1:
        return shape
    core = _largest(_eroded(shape, radius))
    opened = shape & _dilated(core, radius)
    rest = (shape & ~opened).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(rest)
    corners = stats[:, cv2.CC_STAT_AREA] < CORNER_OF_SQUARED_RADIUS * radius**2
    corners[0] = False
    return _largest(opened | np.asarray(corners[labels], bool)) if count > 1 else opened


def _smoothed(shape: Shape) -> Shape:
    sigma = max(
        LEAST_SMOOTHED_PIXELS, OUTLINE_SMOOTHED_OF_RADIUS * _inner_radius(shape)
    )
    return cv2.GaussianBlur(shape.astype(np.float32), (0, 0), sigma) > 0.5


def _cleaned(mask: Shape, neck: float, at: Seconds) -> Shape:
    shape = _filled(_largest(mask))
    if not shape.any():
        raise UserError(
            f"through: the object is not on the picture {at:.2f} s into the join. "
            "Fix: point object.at at it as it is at the cut-out command's --start, "
            "use a shot that holds it for the whole "
            "length, or give the join a shorter length"
        )
    around = np.concatenate((shape[0], shape[-1], shape[:, 0], shape[:, -1]))
    if around.mean() > MOST_OF_THE_FRAME_EDGE:
        raise UserError(
            f"through: the object covers {around.mean():.0%} of the frame's edge, so "
            "it has no closed shape to open. Fix: an object that is seen whole, or "
            "an earlier or later moment of it"
        )
    return _smoothed(_without_what_hangs_on(shape, neck))


def _signed_distance(shape: Shape) -> Field:
    inside = cv2.distanceTransform(shape.astype(np.uint8), cv2.DIST_L2, 5)
    outside = cv2.distanceTransform((~shape).astype(np.uint8), cv2.DIST_L2, 5)
    return np.where(shape, inside - 0.5, 0.5 - outside).astype(np.float32)


def _middle(shape: Shape) -> Point:
    moments = cv2.moments(shape.astype(np.uint8), binaryImage=True)
    return moments["m10"] / moments["m00"], moments["m01"] / moments["m00"]


def _moved(field: Field, across: float, down: float) -> Field:
    by = np.array([[1, 0, across], [0, 1, down]], np.float32)
    height, width = field.shape
    return np.asarray(
        cv2.warpAffine(field, by, (width, height), borderMode=cv2.BORDER_REPLICATE),
        np.float32,
    )


def _smoothed_in_time(middles: list[Point], fps: float) -> list[Point]:
    """A weighted line through the neighbours, so a steady motion doesn't lag."""
    if len(middles) < 2:
        return middles
    sigma = MIDDLES_STEADIED_OVER * fps
    points = np.array(middles)
    smoothed = []
    for number in range(len(points)):
        away = np.arange(len(points)) - number
        weights = np.exp(-0.5 * (away / sigma) ** 2)
        total, first, second = (float(weights @ away**power) for power in (0, 1, 2))
        of_each = weights * (second - first * away) / (total * second - first**2)
        x, y = of_each @ points
        smoothed.append((float(x), float(y)))
    return smoothed


def _reach(fps: float) -> int:
    return round(2 * STEADIED_OVER * fps)


def _steadied(
    field: Callable[[int], Field], middles: list[Point], number: int, fps: float
) -> Field:
    sigma = STEADIED_OVER * fps
    reach = _reach(fps)
    here = middles[number]
    total: Field | None = None
    weights = 0.0
    for other in range(max(0, number - reach), min(len(middles), number + reach + 1)):
        weight = math.exp(-0.5 * ((other - number) / sigma) ** 2)
        there = middles[other]
        moved = weight * _moved(field(other), here[0] - there[0], here[1] - there[1])
        total = moved if total is None else total + moved
        weights += weight
    assert total is not None
    return total / weights


class _Rectangle(NamedTuple):
    middle: Point
    width: float


def _frame_shaped_inside(shape: Shape) -> _Rectangle | None:
    height, width = shape.shape
    kept = shape.astype(np.uint8)

    def centres(wide: int) -> NDArray[np.intp]:
        block = np.ones((math.ceil(wide * height / width), wide), np.uint8)
        anchor = (wide // 2, block.shape[0] // 2)
        left = cv2.erode(
            kept, block, anchor=anchor, borderType=cv2.BORDER_CONSTANT, borderValue=0
        )
        return np.argwhere(left > 0)

    fits, too_wide = 0, width + 1
    while too_wide - fits > 1:
        tried = (fits + too_wide) // 2
        fits, too_wide = (tried, too_wide) if len(centres(tried)) else (fits, tried)
    if not fits:
        return None
    found = centres(fits)
    x, y = _middle(shape)
    down, across = found[((found - (y, x)) ** 2).sum(axis=1).argmin()]
    high = math.ceil(fits * height / width)
    return _Rectangle(
        (float(across) - fits // 2 + fits / 2, float(down) - high // 2 + high / 2), fits
    )


def _fixed_point(aim: float, zoom: float) -> float:
    if zoom <= 1:
        return 0.5
    return min(1.0, max(0.0, (zoom * aim - 0.5) / (zoom - 1)))


def _covering(alpha: NDArray[np.uint8], point: Point) -> Box:
    height, width = alpha.shape
    rows, columns = np.flatnonzero(alpha.any(axis=1)), np.flatnonzero(alpha.any(axis=0))
    if not len(rows):
        return Box(0, 0, width, height)
    left, right = max(0, columns[0] - 1), min(width, columns[-1] + 2)
    top, bottom = max(0, rows[0] - 1), min(height, rows[-1] + 2)
    wide = min(width, max(right - left, math.ceil((bottom - top) * width / height), 2))
    high = min(height, max(math.ceil(wide * height / width), bottom - top, 2))

    def start(first: int, stop: int, side: int, along: float) -> int:
        wanted = round((first + stop) / 2 - along * side)
        return int(min(first, max(stop - side, wanted)))

    return Box(
        start(left, right, wide, point[0]),
        start(top, bottom, high, point[1]),
        wide,
        high,
    )


def opening(
    masks: Sequence[Shape],
    how_far_in: Sequence[float],
    fps: float,
    *,
    rim: float,
    neck: float,
    appear: Sequence[float] | None = None,
    x: float = 0.5,
    y: float = 0.5,
) -> Opening:
    height, width = masks[0].shape
    shapes = [_cleaned(mask, neck, number / fps) for number, mask in enumerate(masks)]
    middles = _smoothed_in_time([_middle(shape) for shape in shapes], fps)

    @lru_cache(maxsize=2 * _reach(fps) + 1)
    def field(number: int) -> Field:
        shape = shapes[number]
        return _signed_distance(shape) - rim * 2 * _inner_radius(shape)

    furthest = max(range(len(how_far_in)), key=lambda number: how_far_in[number])
    into = _frame_shaped_inside(
        _steadied(field, middles, furthest, fps) >= SPARE_PIXELS
    )
    if not into or width / into.width > LARGEST_ZOOM:
        raise UserError(
            "through: the object is too small to fly into: it would have to be "
            f"enlarged more than {LARGEST_ZOOM:g} times. Fix: a larger object, a "
            "moment when it is nearer, or a smaller rim"
        )
    end_zoom = max(1.0, width / into.width)
    down_across = np.mgrid[0:height, 0:width].astype(np.float32)
    zooms, fixed, alphas, boxes = [], [], [], []
    for number, progress in enumerate(how_far_in):
        zoom = end_zoom**progress
        aim = [
            into.middle[axis] + middles[number][axis] - middles[furthest][axis]
            for axis in (0, 1)
        ]
        point = (
            _fixed_point(aim[0] / width, end_zoom),
            _fixed_point(aim[1] / height, end_zoom),
        )
        source_x = point[0] * width * (1 - 1 / zoom) + (down_across[1] + 0.5) / zoom
        source_y = point[1] * height * (1 - 1 / zoom) + (down_across[0] + 0.5) / zoom
        distance = cv2.remap(
            _steadied(field, middles, number, fps),
            (source_x - 0.5).astype(np.float32),
            (source_y - 0.5).astype(np.float32),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )
        covered = np.clip(distance * zoom + 0.5, 0, 1)
        whole = np.round(covered * 255).astype(np.uint8)
        lit = 1.0 if appear is None else appear[number]
        zooms.append(zoom)
        fixed.append(point)
        alphas.append(np.round(covered * 255 * lit).astype(np.uint8))
        boxes.append(_covering(whole, (x, y)))
    return Opening(zooms, fixed, alphas, boxes)
