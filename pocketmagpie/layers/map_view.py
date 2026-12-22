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


def _main_part(land: maps.Land, shape: int) -> list[Extent]:
    rings = land.rings_of(shape)
    level = land.level(0)
    main = max(rings, key=lambda ring: _area(level.ring(ring)))
    left, top, right, bottom = land.boxes[main]
    reach = PART_OF_A_REGION_WITHIN * max(right - left, bottom - top)
    middle = (left + right) / 2
    found = []
    for ring in rings:
        west, north, east, south = land.boxes[ring]
        shift = wrapped((west + east) / 2 - middle) - ((west + east) / 2 - middle)
        west, east = west + shift, east + shift
        across = max(0, west - right, left - east)
        down = max(0, north - bottom, top - south)
        if math.hypot(across, down) <= reach:
            found.append(Extent(west, east, north, south))
    return found


def extents(spot: Spot) -> list[Extent]:
    if spot.shape is None:
        x, y = spot.point
        return [Extent(x, x, y, y)]
    return _main_part(maps.land(), spot.shape)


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
