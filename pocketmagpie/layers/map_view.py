import math
from collections.abc import Sequence
from typing import Literal, NamedTuple

import numpy as np

from pocketmagpie import maps
from pocketmagpie.keys import Ease, eased_value
from pocketmagpie.places import Spot
from pocketmagpie.state import Seconds, frame_at

EQUATOR_KM = 40075.0
PART_OF_A_REGION_WITHIN = 0.25


class Extent(NamedTuple):
    left: float
    right: float
    top: float
    bottom: float


class View(NamedTuple):
    x: float
    y: float
    height: float


class Stop(NamedTuple):
    at: Seconds
    ease: Ease | Literal["hold"]
    view: View


def wrapped(distance: float) -> float:
    return (distance + 0.5) % 1 - 0.5


def _area(ring: np.ndarray) -> float:
    x, y = ring[:, 0].astype(float), ring[:, 1].astype(float)
    return abs(float(x @ np.roll(y, -1) - y @ np.roll(x, -1))) / 2


def _shape_extents(land: maps.Land, shape: int) -> list[Extent]:
    rings = land.rings_of(shape)
    level = land.level(0)
    main = max(range(len(rings)), key=lambda n: _area(level.ring(rings[n])))
    west, north, east, south = land.boxes[rings].T.copy()
    middle = (west + east) / 2
    shift = wrapped(middle - middle[main]) - (middle - middle[main])
    west, east = west + shift, east + shift
    longest = max(east[main] - west[main], south[main] - north[main])
    reach = PART_OF_A_REGION_WITHIN * longest

    def near(taken: np.ndarray) -> np.ndarray:
        across = np.maximum(west[:, None] - east[taken], west[taken] - east[:, None])
        down = np.maximum(north[:, None] - south[taken], north[taken] - south[:, None])
        apart = np.hypot(across.clip(0), down.clip(0))
        found: np.ndarray = (apart <= reach).any(axis=1)
        return found

    taken = near(np.array([main]))
    newest = taken
    while land.kinds[rings[main]] == maps.REGION and newest.any():
        newest = near(newest) & ~taken
        taken |= newest
    return [Extent(west[n], east[n], north[n], south[n]) for n in np.flatnonzero(taken)]


def extents(spot: Spot) -> list[Extent]:
    x, y = spot.point
    own = [Extent(x, x, y, y)]
    if spot.shape is None:
        return own
    return own + _shape_extents(maps.land(), spot.shape)


def _narrowest_cover(found: Sequence[Extent]) -> tuple[float, float]:
    spans = sorted((each.left % 1, each.right - each.left) for each in found)
    reach = max(start + width - 1 for start, width in spans)
    widest, left = 0.0, 0.0
    for start, width in spans:
        if start - reach > widest:
            widest, left = start - reach, start
        reach = max(reach, start + width)
    return (left, 1 - widest) if widest else (0.0, 1.0)


def fitted(
    spots: Sequence[Spot], margin: float, closest_km: float, aspect: float
) -> View:
    found = [extent for spot in spots for extent in extents(spot)]
    left, width = _narrowest_cover(found)
    top = min(each.top for each in found)
    bottom = max(each.bottom for each in found)
    y = (top + bottom) / 2
    around = EQUATOR_KM * math.cos(math.radians(maps.latitude_of(y)))
    span = 1 - 2 * margin
    height = max((bottom - top) / span, width / (span * aspect), closest_km / around)
    return View((left + width / 2) % 1, y, height)


def between(start: View, end: View, share: float) -> View:
    ratio = end.height / start.height
    height = start.height * ratio**share
    moved = share
    if abs(ratio - 1) > 1e-6:
        moved = (height - start.height) / (end.height - start.height)
    return View(
        (start.x + wrapped(end.x - start.x) * moved) % 1,
        start.y + (end.y - start.y) * moved,
        height,
    )


def view_on_frame(stops: Sequence[Stop], fps: float, frame: int) -> View:
    times = [frame_at(stop.at, fps) for stop in stops]
    if frame < times[0]:
        return stops[0].view
    for number in range(1, len(stops)):
        start, end = times[number - 1], times[number]
        if end <= start or frame >= end:
            continue
        before, after = stops[number - 1], stops[number]
        if after.ease == "hold":
            return before.view
        progress = (frame - start) / (end - start)
        return between(before.view, after.view, eased_value(after.ease, progress))
    return stops[-1].view


def on_screen(
    view: View, point: tuple[float, float], size: tuple[int, int]
) -> tuple[float, float]:
    width, height = size
    scale = height / view.height
    x, y = point
    return (
        wrapped(x - view.x) * scale + width / 2,
        (y - view.y) * scale + height / 2,
    )
