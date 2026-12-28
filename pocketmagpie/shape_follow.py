from collections.abc import Callable, Iterator
from itertools import pairwise
from math import ceil, floor
from pathlib import Path
from typing import Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.cutouts import pictures_of
from pocketmagpie.state import State, refuse_links, short_fingerprint

FOLLOW_VERSION = 2
CHUNK_FRAMES = 60
MOST_FEATURES = 400
FEATURES_APART = 5, 3, 2
FEWEST_GOOD = 8
MOST_ROUND_TRIP_PIXELS = 1.0
# OpenCV's own 3 takes a subject that moves 2 pixels a frame for the still background.
MOST_OFF_PIXELS = 1.0
# With OpenCV's own 21, points at a subject's edge take in the background and the fit
# drifts: half as far off with 11, on a synthetic patch moving over a still picture.
FLOW_WINDOW = (11, 11)
# A flow window that reaches past the thing also sees the still background, and then the
# shape lags: points stay half a window and a pixel inside.
EDGE_PIXELS = FLOW_WINDOW[0] // 2 + 1

Affine = tuple[float, float, float, float, float, float]
Matrix = NDArray[np.float64]
Picture = NDArray[np.uint8]
Polygon = NDArray[np.float64]


class Track(State):
    first: int
    from_drawn_in_mask_pixels: list[Affine]
    lost: list[bool]

    def matrix(self, place: float) -> Matrix:
        found = self.from_drawn_in_mask_pixels
        number = min(max(0, place - self.first), len(found) - 1)
        before, after = (
            as_square(found[each]) for each in (floor(number), ceil(number))
        )
        return before + (after - before) * (number - floor(number))

    def lost_share(self, shown: Callable[[int], bool] = lambda _: True) -> float:
        lost = [
            lost for frame, lost in enumerate(self.lost, self.first) if shown(frame)
        ]
        return round(min(1, sum(lost) / max(1, len(lost) - 1)), 3)


def as_square(affine: Affine) -> Matrix:
    return np.array([affine[:3], affine[3:], (0, 0, 1)], float)


def as_affine(matrix: Matrix) -> Affine:
    a, b, c, d, e, f = (float(each) for each in matrix[:2].ravel())
    return a, b, c, d, e, f


def moved(points: Polygon, matrix: Matrix) -> Polygon:
    return np.asarray(points @ matrix[:2, :2].T + matrix[:2, 2])


class Footage(NamedTuple):
    proxy: Path
    size: tuple[int, int]
    rate: float
    first: int
    last: int


def follow(cache: Path, footage: Footage, at: int, inside: Polygon | None) -> Track:
    path = cache / f"{_track_key(footage, at, inside)}.json"
    if path.exists():
        return Track.load(path)
    found = _followed(footage, at, inside)
    refuse_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    found.save(path)
    return found


def _track_key(footage: Footage, at: int, inside: Polygon | None) -> str:
    stat = footage.proxy.stat()
    wanted = [
        FOLLOW_VERSION,
        footage.proxy.name,
        stat.st_size,
        stat.st_mtime_ns,
        footage.size,
        footage.first,
        footage.last,
        at,
        None if inside is None else np.round(inside, 3).tolist(),
    ]
    return short_fingerprint(wanted, 24)


def _followed(footage: Footage, at: int, inside: Polygon | None) -> Track:
    after = list(_steps(footage, at, footage.last, inside))
    before = list(_steps(footage, at, footage.first, inside))[::-1]
    everything = [*before, (np.eye(3), False), *after]
    return Track(
        first=at - len(before),
        from_drawn_in_mask_pixels=[as_affine(matrix) for matrix, _ in everything],
        lost=[lost for _, lost in everything],
    )


def _pictures(footage: Footage, start: int, stop: int) -> Iterator[Picture]:
    step = 1 if stop >= start else -1
    total = abs(stop - start) + 1
    for done in range(0, total, CHUNK_FRAMES):
        count = min(CHUNK_FRAMES, total - done)
        near = start + step * done
        low = near if step > 0 else near - count + 1
        chunk = list(
            pictures_of(footage.proxy, footage.size, low, count, footage.rate, "gray")
        )
        # A proxy can hold a frame less than its stated length.
        chunk += chunk[-1:] * (count - len(chunk))
        yield from (each[..., 0] for each in chunk[::step])


def _steps(
    footage: Footage, at: int, stop: int, inside: Polygon | None
) -> Iterator[tuple[Matrix, bool]]:
    if stop == at:
        return
    total = np.eye(3)
    for before, after in pairwise(_pictures(footage, at, stop)):
        now = None if inside is None else moved(inside, total)
        step = _motion(before, after, now)
        if step is not None:
            total = step @ total
        yield total, step is None


def _filled(polygon: Polygon, shape: tuple[int, ...]) -> Picture:
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.round(polygon).astype(np.int32)], 255)
    return mask


def _shrunk(mask: Picture) -> Picture:
    side = 2 * EDGE_PIXELS + 1
    return np.asarray(cv2.erode(mask, np.ones((side, side), np.uint8)), np.uint8)


def corners(
    picture: Picture, where: Picture | None, apart: int = FEATURES_APART[0]
) -> Any:
    return cv2.goodFeaturesToTrack(
        picture, MOST_FEATURES, qualityLevel=0.01, minDistance=apart, mask=where
    )


def enough(points: Any) -> bool:
    return points is not None and len(points) >= FEWEST_GOOD


def _features(picture: Picture, inside: Polygon | None) -> Any:
    if inside is None:
        return corners(picture, None)
    filled = _filled(inside, picture.shape)
    clear_of_the_edge = _shrunk(filled)
    for apart in FEATURES_APART:
        found = corners(picture, clear_of_the_edge, apart)
        if enough(found):
            return found
    return corners(picture, filled)


def _flowed(before: Picture, after: Picture, points: Any) -> tuple[Any, Any, Any]:
    return cv2.calcOpticalFlowPyrLK(before, after, points, None, winSize=FLOW_WINDOW)


def _motion(before: Picture, after: Picture, inside: Polygon | None) -> Matrix | None:
    points = _features(before, inside)
    return motion_of(points, before, after) if enough(points) else None


def motion_of(points: Any, before: Picture, after: Picture) -> Matrix | None:
    there, found, _ = _flowed(before, after, points)
    back, returned, _ = _flowed(after, before, there)
    round_trip = np.linalg.norm((back - points).reshape(-1, 2), axis=1)
    good = (found.ravel() == 1) & (returned.ravel() == 1)
    good &= round_trip < MOST_ROUND_TRIP_PIXELS
    if good.sum() < FEWEST_GOOD:
        return None
    affine, _ = cv2.estimateAffinePartial2D(
        points[good],
        there[good],
        method=cv2.RANSAC,
        ransacReprojThreshold=MOST_OFF_PIXELS,
    )
    if affine is None:
        return None
    return np.vstack([affine, (0, 0, 1)])
