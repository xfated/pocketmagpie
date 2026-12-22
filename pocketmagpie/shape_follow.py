from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.cutouts import pictures_of
from pocketmagpie.state import State, refuse_links, short_fingerprint

FOLLOW_VERSION = 1
CHUNK_FRAMES = 60
MOST_FEATURES = 400
FEWEST_GOOD = 8
MOST_ROUND_TRIP_PIXELS = 1.0
# OpenCV's own 3 takes a subject that moves 2 pixels a frame for the still background.
MOST_OFF_PIXELS = 1.0
# With OpenCV's own 21, points at a subject's edge take in the background and the fit
# drifts: half as far off with 11, on a synthetic patch moving over a still picture.
FLOW_WINDOW = (11, 11)
INSIDE_GROWTH_OF_HEIGHT = 0.02

Affine = tuple[float, float, float, float, float, float]
Matrix = NDArray[np.float64]
Picture = NDArray[np.uint8]
Polygon = NDArray[np.float64]


class Track(State):
    first: int
    from_drawn_in_mask_pixels: list[Affine]
    lost: list[bool]

    def matrix(self, frame: int) -> Matrix:
        found = self.from_drawn_in_mask_pixels
        return as_square(found[min(max(0, frame - self.first), len(found) - 1)])

    @property
    def lost_share(self) -> float:
        return round(sum(self.lost) / max(1, len(self.lost) - 1), 3)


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
    path = cache / f"{track_key(footage, at, inside)}.json"
    if path.exists():
        return Track.load(path)
    found = _followed(footage, at, inside)
    refuse_links(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    found.save(path)
    return found


def track_key(footage: Footage, at: int, inside: Polygon | None) -> str:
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
        where = None if inside is None else _around(moved(inside, total), before.shape)
        step = _motion(before, after, where)
        if step is not None:
            total = step @ total
        yield total, step is None


def _around(polygon: Polygon, shape: tuple[int, ...]) -> Picture:
    mask = np.zeros(shape, np.uint8)
    cv2.fillPoly(mask, [np.round(polygon).astype(np.int32)], 255)
    grown = 2 * max(1, round(INSIDE_GROWTH_OF_HEIGHT * shape[0])) + 1
    return np.asarray(cv2.dilate(mask, np.ones((grown, grown), np.uint8)), np.uint8)


def _flowed(before: Picture, after: Picture, points: Any) -> tuple[Any, Any, Any]:
    return cv2.calcOpticalFlowPyrLK(before, after, points, None, winSize=FLOW_WINDOW)


def _motion(before: Picture, after: Picture, where: Picture | None) -> Matrix | None:
    points = cv2.goodFeaturesToTrack(
        before, MOST_FEATURES, qualityLevel=0.01, minDistance=5, mask=where
    )
    if points is None or len(points) < FEWEST_GOOD:
        return None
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
