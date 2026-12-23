import math
from itertools import pairwise
from typing import Literal, NamedTuple

from pocketmagpie.state import Seconds

Does = Literal["sit", "hop", "peck", "land", "fly"]
MOVING: tuple[Does, ...] = ("hop", "land", "fly")
Point = tuple[float, float]
Keys = list[tuple[Seconds, float]]

SIT_LEAN: Keys = [(0, 0), (0.55, 0), (0.9, 16), (1.35, 16), (1.75, -6)]
PECK_LEAN: Keys = [(0, 4), (0.7, 4), (1.15, 58), (1.55, 58), (2.05, -8)]
SETTLE_LEAN: Keys = [(0, -16), (0.22, 12), (0.5, 0)]
HOPS: list[tuple[Seconds, Seconds]] = [(0.35, 0.62), (0.78, 1.05), (1.21, 1.48)]
HOPPING_SECONDS = HOPS[-1][1]
HOP_LEAN, HOP_TILT = 18, 9
HOP_ARC_UNITS = 34
LAND_SECONDS: Seconds = 1.35
SETTLE_SECONDS: Seconds = 0.5
LAND_BEATS_A_SECOND = 3.6
LAND_LEANS = 28, -16
FLY_BEATS_A_SECOND = 3.3
FLY_LEAN = 24
FLY_BOB_UNITS = 32


class Bird(NamedTuple):
    x: float
    y: float
    lean: float
    flap: float | None = None
    on_the_ground: float = 1
    above: float = 0


class Action(NamedTuple):
    does: Does
    start: Point
    end: Point
    pixels_per_unit: float
    last_frame_at: Seconds


def _mix(a: float, b: float, share: float) -> float:
    return a + (b - a) * share


def _between(at: Seconds, start: Seconds, end: Seconds) -> float:
    share = min(max((at - start) / (end - start), 0.0), 1.0)
    return share * share * (3 - 2 * share)


def _keyed(at: Seconds, keys: Keys) -> float:
    for (start, first), (end, second) in pairwise(keys):
        if at < end:
            return _mix(first, second, _between(at, start, end))
    return keys[-1][1]


def arrival_seconds(action: Action) -> Seconds:
    there = action.last_frame_at
    if action.does == "hop":
        return min(HOPPING_SECONDS, there)
    if action.does == "land":
        return min(LAND_SECONDS, max(there - SETTLE_SECONDS, there / 2))
    return there


def _share(at: Seconds, arrival: Seconds) -> float:
    return 1.0 if at >= arrival - 1e-9 else at / arrival


def _hop(action: Action, at: Seconds) -> Bird:
    hopping = _share(at, arrival_seconds(action)) * HOPPING_SECONDS
    done = [min(max((hopping - a) / (b - a), 0.0), 1.0) for a, b in HOPS]
    share = sum(done) / len(HOPS)
    arc = sum(math.sin(hop * math.pi) for hop in done)
    x, y = (_mix(a, b, share) for a, b in zip(action.start, action.end, strict=True))
    return Bird(x, y, HOP_LEAN - HOP_TILT * arc, above=HOP_ARC_UNITS * arc)


def _land(action: Action, at: Seconds) -> Bird:
    arrival = arrival_seconds(action)
    share = _share(at, arrival)
    if share >= 1:
        return Bird(*action.end, _keyed(at - arrival, SETTLE_LEAN))
    (x0, y0), (x1, y1) = action.start, action.end
    return Bird(
        _mix(x0, x1, 1 - (1 - share) ** 1.5),
        _mix(y0, y1, share**2),
        _mix(*LAND_LEANS, _between(share, 0.55, 1)),
        math.sin(at * LAND_BEATS_A_SECOND * math.tau + 0.6),
        _between(share, 0.8, 1),
    )


def _fly(action: Action, at: Seconds) -> Bird:
    share = _share(at, arrival_seconds(action))
    (x0, y0), (x1, y1) = action.start, action.end
    bob = FLY_BOB_UNITS * action.pixels_per_unit * math.sin(at * 5) * (1 - share)
    flap = math.sin(at * FLY_BEATS_A_SECOND * math.tau)
    if math.sin(at * 2.6 + 0.4) < -0.2:
        flap = 0.55 + 0.1 * flap
    return Bird(_mix(x0, x1, share), _mix(y0, y1, share) + bob, FLY_LEAN, flap, 0)


def bird_at(action: Action, at: Seconds) -> Bird:
    if action.does == "hop":
        return _hop(action, at)
    if action.does == "land":
        return _land(action, at)
    if action.does == "fly":
        return _fly(action, at)
    keys = PECK_LEAN if action.does == "peck" else SIT_LEAN
    return Bird(*action.end, _keyed(at, keys))
