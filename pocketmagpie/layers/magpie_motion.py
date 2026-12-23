import math
from itertools import pairwise
from typing import Literal, NamedTuple

from pocketmagpie.state import Seconds

Does = Literal["sit", "walk", "peck", "land", "fly"]
MOVING: tuple[Does, ...] = ("walk", "land", "fly")
Point = tuple[float, float]
Feet = tuple[Point, Point]

WALK_UNITS_PER_SECOND = 200
STRIDE_UNITS = 15
LAND_SECONDS: Seconds = 1.35
SETTLE_SECONDS: Seconds = 0.5
LAND_ARC_UNITS = 130
FLY_BOB_UNITS = 30


class Pose(NamedTuple):
    lean: float = 24
    head: float = 0
    neck: float = 0
    tail: float = 0
    lift: float = 0
    feet: Feet = ((8, 0), (-8, 0))
    wing: float = 0
    flap: float = 0
    tuck: float = 0
    beak: float = 0
    blink: float = 0


class Bird(NamedTuple):
    pose: Pose
    x: float
    y: float
    on_the_ground: float


class Action(NamedTuple):
    does: Does
    start: Point
    end: Point
    pixels_per_unit: float
    last_frame_at: Seconds


SITTING = Pose(lean=32, feet=((7, 0), (-9, 0)))
STANDING = Pose(lean=20, feet=((10, 0), (-6, 0)))
PECKING_FROM = Pose(lean=30, feet=((7, 0), (-8, 0)))
PERCHED = Pose(lean=30)

Keys = list[tuple[Seconds, Pose]]


def _sit_keys() -> Keys:
    down = SITTING._replace(head=24, lean=20, neck=0.4)
    up = SITTING._replace(lean=42, head=-12, tail=10)
    rest = SITTING._replace(lean=38, head=-10)
    return [
        (0, SITTING),
        (0.5, SITTING),
        (0.62, SITTING._replace(tail=14)),
        (0.76, SITTING._replace(tail=-5)),
        (0.86, SITTING),
        (1.05, down),
        (1.4, down),
        (1.6, up),
        (1.75, rest._replace(tail=-2)),
        (3, rest),
    ]


def _peck_keys() -> Keys:
    low = PECKING_FROM._replace(lean=-14, neck=0.8, head=44, tail=6)
    struck = low._replace(head=54, beak=0.6)
    up = PECKING_FROM._replace(lean=40, head=-12)
    return [
        (0, PECKING_FROM),
        (0.55, PECKING_FROM),
        (0.7, PECKING_FROM._replace(tail=16)),
        (0.86, PECKING_FROM._replace(tail=-5)),
        (1.0, PECKING_FROM),
        (1.3, low),
        (1.42, struck),
        (1.54, low),
        (1.66, struck),
        (1.8, low),
        (2.1, up),
    ]


def _settle_keys() -> Keys:
    return [
        (0, PERCHED._replace(lift=-12, lean=20, tail=30)),
        (0.2, PERCHED._replace(tail=-6)),
        (0.35, PERCHED._replace(tail=10)),
        (0.5, PERCHED),
        (1.25, PERCHED._replace(lean=36, head=-8)),
    ]


def _mix(a: float, b: float, share: float) -> float:
    return a + (b - a) * share


def _eased(share: float) -> float:
    share = min(max(share, 0.0), 1.0)
    return share * share * (3 - 2 * share)


def _between(at: Seconds, start: Seconds, end: Seconds) -> float:
    return _eased((at - start) / (end - start))


def _blend(first: Pose, second: Pose, share: float) -> Pose:
    feet = tuple(
        tuple(_mix(a, b, share) for a, b in zip(one, other, strict=True))
        for one, other in zip(first.feet, second.feet, strict=True)
    )
    mixed = {
        name: _mix(getattr(first, name), getattr(second, name), share)
        for name in Pose._fields
        if name != "feet"
    }
    return Pose(feet=feet, **mixed)  # type: ignore[arg-type]


def _keyed(at: Seconds, keys: Keys) -> Pose:
    for (start, first), (end, second) in pairwise(keys):
        if at < end:
            return _blend(first, second, _between(at, start, end))
    return keys[-1][1]


def _blinking(pose: Pose, at: Seconds, *starts: Seconds) -> Pose:
    return pose._replace(blink=float(any(s < at < s + 0.1 for s in starts)))


def _walking(pose: Pose, travelled_units: float) -> Pose:
    cycles = travelled_units / (4 * STRIDE_UNITS)
    feet = []
    for offset in (0, 0.5):
        phase = (cycles + offset) % 1
        if phase < 0.5:
            feet.append((STRIDE_UNITS * (1 - 4 * phase) + 2, 0.0))
        else:
            along = STRIDE_UNITS * (4 * (phase - 0.5) - 1) + 2
            feet.append((along, -9 * math.sin((phase - 0.5) * math.tau)))
    nod = math.sin(cycles * 2 * math.tau)
    return pose._replace(
        feet=(feet[0], feet[1]),
        neck=0.35 + 0.3 * nod,
        lift=1.5 * abs(math.sin(cycles * math.tau)),
        tail=2 * nod,
    )


def _flying(pose: Pose, flap: float, tuck: float = 1) -> Pose:
    return pose._replace(wing=1, flap=flap, tuck=tuck, feet=((8, 0), (-8, 0)))


def _units_apart(action: Action) -> float:
    return math.dist(action.start, action.end) / action.pixels_per_unit


def arrival_seconds(action: Action) -> Seconds:
    there = action.last_frame_at
    if action.does == "walk":
        return min(_units_apart(action) / WALK_UNITS_PER_SECOND, there)
    if action.does == "land":
        return min(LAND_SECONDS, max(there - SETTLE_SECONDS, there / 2))
    return there


def _share(at: Seconds, arrival: Seconds) -> float:
    return 1.0 if at >= arrival - 1e-9 else at / arrival


def _walk(action: Action, at: Seconds) -> Bird:
    arrival = arrival_seconds(action)
    share = _share(at, arrival)
    travelled = share * _units_apart(action)
    walking = _walking(STANDING._replace(lean=14), travelled)
    pose = _blend(walking, STANDING, _between(at, arrival - 0.1, arrival))
    x, y = (_mix(a, b, share) for a, b in zip(action.start, action.end, strict=True))
    return Bird(_blinking(pose, at, arrival + 1), x, y, 1)


def _land(action: Action, at: Seconds) -> Bird:
    arrival = arrival_seconds(action)
    share = _share(at, arrival)
    if share >= 1:
        since = at - arrival
        pose = _blinking(_keyed(since, _settle_keys()), since, 1.4)
        return Bird(pose, *action.end, 1)
    (x0, y0), (x1, y1) = action.start, action.end
    flare = _between(share, 0.65, 0.95)
    arc = LAND_ARC_UNITS * action.pixels_per_unit
    x = _mix(x0, x1, 1 - (1 - share) ** 1.5)
    y = _mix(y0, y1, share**2) - arc * math.sin(share * math.pi) * (1 - share)
    braking = PERCHED._replace(lean=_mix(2, 56, flare), tail=_mix(0, -16, flare))
    flap = math.sin(at * _mix(4, 5, share) * math.tau)
    pose = _flying(braking, flap, 1 - _between(share, 0.75, 0.95))
    pose = pose._replace(wing=1 - _between(share, 0.94, 1))
    return Bird(pose, x, y, _between(share, 0.8, 1))


def _fly(action: Action, at: Seconds) -> Bird:
    share = _share(at, arrival_seconds(action))
    (x0, y0), (x1, y1) = action.start, action.end
    bob = FLY_BOB_UNITS * action.pixels_per_unit * math.sin(at * 5) * (1 - share)
    flap = math.sin(at * 4.1 * math.tau)
    if math.sin(at * 2.6 + 0.4) < -0.2:
        flap *= 0.25
    pose = _flying(Pose(lean=6), flap)
    return Bird(pose, _mix(x0, x1, share), _mix(y0, y1, share) + bob, 0)


def bird_at(action: Action, at: Seconds) -> Bird:
    if action.does == "walk":
        return _walk(action, at)
    if action.does == "land":
        return _land(action, at)
    if action.does == "fly":
        return _fly(action, at)
    if action.does == "peck":
        pose = _blinking(_keyed(at, _peck_keys()), at, 0.3, 2.55)
    else:
        pose = _blinking(_keyed(at, _sit_keys()), at, 0.3, 1.84)
    return Bird(pose, *action.end, 1)
