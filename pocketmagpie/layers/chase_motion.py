import math
from bisect import bisect_right
from collections.abc import Callable
from itertools import pairwise
from typing import NamedTuple

import numpy as np

from pocketmagpie.layers.chase_assets import (
    BirdTracks,
    CatTracks,
    Chase,
    Dust,
    Mover,
    Pose,
    Track,
    assets,
)
from pocketmagpie.state import Seconds

SMEAR_SECONDS: Seconds = 1 / 30
GHOST_SECONDS: Seconds = 1 / 90
CAT_GHOSTS, BIRD_GHOSTS = 3, 2
LEAST_SMEAR_FOR_GHOSTS = 0.25
SMEAR_OF_DISTANCE = 2.1
DUST_SECONDS: Seconds = 0.24
FEATHER_SWAY, FEATHER_SWAYS_A_SECOND = 26, 5
FEATHER_FALL_A_SECOND = 115
FEATHER_ROCK_DEGREES = 40
CAT_REACH, CAT_MIDDLE_HEIGHT = 190, 60
BIRD_REACH = 120
SEARCHED_SECONDS: Seconds = 20
SEARCH_STEP: Seconds = 1 / 120

Points = tuple[float, ...]


class Variation(NamedTuple):
    stride_phase: float = 0
    wing_phase: float = 0
    bird_height: float = 0
    bird_delay: Seconds = 0
    leap_height: float = 1


class Body(NamedTuple):
    x: float
    height: float
    turn: float
    stretch: float
    smear: float
    facing: int


class CatNow(NamedTuple):
    body: Body
    moved: tuple[float, float]
    pose: Points
    ghosts: tuple[Points, ...]
    wag: float
    tilt: float


class BirdNow(NamedTuple):
    body: Body
    moved: tuple[float, float]
    flap: float
    ghosts: tuple[float, ...]


class Puff(NamedTuple):
    x: float
    age: float
    strength: float
    number: int


class FeatherNow(NamedTuple):
    x: float
    height: float
    turn: float


class View(NamedTuple):
    left: float
    right: float
    top: float
    bottom: float


def variation(seed: int) -> Variation:
    chance = np.random.default_rng([seed, 0]).random(5)
    return Variation(
        float(chance[0]),
        float(chance[1]),
        float((chance[2] - 0.5) * 16),
        float((chance[3] - 0.5) * 0.03),
        float(0.92 + 0.16 * chance[4]),
    )


def eased(keys: Track, at: Seconds) -> float:
    if at <= keys[0][0]:
        return keys[0][1]
    for (start, first), (end, second) in pairwise(keys):
        if at < end:
            share = (at - start) / (end - start)
            return first + (second - first) * share * share * (3 - 2 * share)
    return keys[-1][1]


def _end_slope(near: float, far: float, near_slope: float, far_slope: float) -> float:
    slope = ((2 * near + far) * near_slope - near * far_slope) / (near + far)
    if np.sign(slope) != np.sign(near_slope):
        return 0
    too_steep = abs(slope) > 3 * abs(near_slope)
    if np.sign(near_slope) != np.sign(far_slope) and too_steep:
        return 3 * near_slope
    return slope


def _slopes(keys: Track) -> list[float]:
    times, values = (list(column) for column in zip(*keys, strict=True))
    steps = [b - a for a, b in pairwise(times)]
    rises = [(b - a) / h for (a, b), h in zip(pairwise(values), steps, strict=True)]
    if len(rises) == 1:
        return rises * 2
    inner = []
    for (before, after), (first, second) in zip(
        pairwise(steps), pairwise(rises), strict=True
    ):
        if first * second <= 0:
            inner.append(0.0)
            continue
        heavier, lighter = 2 * after + before, after + 2 * before
        inner.append((heavier + lighter) / (heavier / first + lighter / second))
    start = _end_slope(steps[0], steps[1], rises[0], rises[1])
    end = _end_slope(steps[-1], steps[-2], rises[-1], rises[-2])
    return [start, *inner, end]


def travelling(keys: Track, at: Seconds) -> float:
    """Smooth through the keys without overshoot, and on at the end speeds outside them."""
    slopes = _slopes(keys) if len(keys) > 1 else [0.0]
    if at <= keys[0][0]:
        return keys[0][1] + slopes[0] * (at - keys[0][0])
    if at >= keys[-1][0]:
        return keys[-1][1] + slopes[-1] * (at - keys[-1][0])
    n = bisect_right([time for time, _ in keys], at) - 1
    (start, first), (end, second) = keys[n], keys[n + 1]
    step = end - start
    t = (at - start) / step
    return (
        (2 * t**3 - 3 * t**2 + 1) * first
        + (t**3 - 2 * t**2 + t) * step * slopes[n]
        + (-2 * t**3 + 3 * t**2) * second
        + (t**3 - t**2) * step * slopes[n + 1]
    )


def stepped(keys: Track, at: Seconds) -> float:
    found = keys[0][1]
    for time, value in keys:
        if at >= time:
            found = value
    return found


def body_at(mover: Mover, at: Seconds) -> Body:
    return Body(
        travelling(mover.x, at),
        travelling(mover.height, at),
        eased(mover.turn, at),
        eased(mover.stretch, at),
        eased(mover.smear, at),
        int(stepped(mover.facing, at)),
    )


def _moved(mover: Mover, at: Seconds, smear_seconds: Seconds) -> tuple[float, float]:
    before = at - smear_seconds
    return (
        travelling(mover.x, at) - travelling(mover.x, before),
        travelling(mover.height, at) - travelling(mover.height, before),
    )


def ran(mover: Mover, at: Seconds) -> float:
    """How far it has run forwards since its first key: turning round keeps the legs going the right way."""
    total, since = 0.0, mover.x[0][0]
    facing = mover.facing[0][1]
    for time, turned in mover.facing[1:]:
        if at < time:
            break
        total += facing * (travelling(mover.x, time) - travelling(mover.x, since))
        since, facing = time, turned
    return total + facing * (travelling(mover.x, at) - travelling(mover.x, since))


def pose_points(pose: Pose) -> np.ndarray:
    return np.array(
        [
            *pose.hip,
            *pose.shoulder,
            pose.arch,
            *pose.head,
            *pose.fore_near,
            *pose.fore_far,
            *pose.hind_near,
            *pose.hind_far,
        ],
        float,
    )


def gallop(strides: float) -> np.ndarray:
    """A closed Catmull-Rom curve through the drawings of one stride."""
    cat = assets().cat
    drawings = [pose_points(cat.poses[name]) for name in cat.gallop]
    position = (strides % 1) * len(drawings)
    n = int(position)
    f = position - n
    a, b, c, d = (drawings[(n + k) % len(drawings)] for k in (-1, 0, 1, 2))
    return np.asarray(
        0.5
        * (
            2 * b
            + (c - a) * f
            + (2 * a - 5 * b + 4 * c - d) * f**2
            + (3 * b - a - 3 * c + d) * f**3
        )
    )


def cat_pose(tracks: CatTracks, at: Seconds, varied: Variation) -> Points:
    cat = assets().cat
    pose = gallop(ran(tracks, at) / cat.stride + varied.stride_phase)
    weights = {name: eased(keys, at) for name, keys in tracks.poses.items()}
    pose = pose * (1 - sum(weights.values()))
    for name, weight in weights.items():
        pose += weight * pose_points(cat.poses[name])
    return tuple(float(n) for n in np.round(pose, 3))


def cat_at(chase: Chase, at: Seconds, pace: float, varied: Variation) -> CatNow:
    tracks = chase.cat
    body = body_at(tracks, at)
    body = body._replace(height=body.height * varied.leap_height)
    ghosts: tuple[Points, ...] = ()
    if body.smear > LEAST_SMEAR_FOR_GHOSTS:
        ghosts = tuple(
            cat_pose(tracks, at - k * GHOST_SECONDS * pace, varied)
            for k in range(1, CAT_GHOSTS + 1)
        )
    return CatNow(
        body,
        _moved(tracks, at, SMEAR_SECONDS * pace),
        cat_pose(tracks, at, varied),
        ghosts,
        tracks.wag.degrees * math.sin(at * tracks.wag.speed),
        eased(tracks.tilt, at),
    )


def _flap(tracks: BirdTracks, at: Seconds, varied: Variation) -> float:
    return math.sin((at * tracks.beats + varied.wing_phase) * math.tau)


def bird_at(chase: Chase, at: Seconds, pace: float, varied: Variation) -> BirdNow:
    tracks = chase.bird
    at += varied.bird_delay
    body = body_at(tracks, at)
    body = body._replace(height=body.height + varied.bird_height)
    ghosts: tuple[float, ...] = ()
    if body.smear > LEAST_SMEAR_FOR_GHOSTS:
        ghosts = tuple(
            _flap(tracks, at - k * GHOST_SECONDS * pace, varied)
            for k in range(1, BIRD_GHOSTS + 1)
        )
    moved = _moved(tracks, at, SMEAR_SECONDS * pace)
    return BirdNow(body, moved, _flap(tracks, at, varied), ghosts)


def _puff(dust: Dust, number: int, at: Seconds) -> Puff:
    return Puff(dust.x, (at - dust.at) / DUST_SECONDS, dust.strength, number)


def dust_at(chase: Chase, at: Seconds) -> tuple[Puff, ...]:
    puffs = (_puff(dust, number, at) for number, dust in enumerate(chase.dust))
    return tuple(puff for puff in puffs if 0 <= puff.age < 1)


def feather_at(chase: Chase, at: Seconds) -> FeatherNow | None:
    lost = chase.feather
    age = at - lost.at
    if age < 0:
        return None
    swing = age * FEATHER_SWAYS_A_SECOND
    return FeatherNow(
        lost.x + FEATHER_SWAY * math.sin(swing),
        lost.height - FEATHER_FALL_A_SECOND * age,
        FEATHER_ROCK_DEGREES * math.cos(swing),
    )


def _reaches(
    view: View, x: float, height: float, reach: float, moved: tuple[float, float]
) -> bool:
    return view.left - reach - max(moved[0], 0) < x < view.right + reach - min(
        moved[0], 0
    ) and view.top - reach + min(moved[1], 0) < -height < view.bottom + reach + max(
        moved[1], 0
    )


def _trail(body: Body, moved: tuple[float, float]) -> tuple[float, float]:
    length = body.smear * SMEAR_OF_DISTANCE
    return moved[0] * length, moved[1] * length


def seen(chase: Chase, at: Seconds, pace: float, varied: Variation, view: View) -> bool:
    cat = body_at(chase.cat, at)
    height = cat.height * varied.leap_height + CAT_MIDDLE_HEIGHT
    trail = _trail(cat, _moved(chase.cat, at, SMEAR_SECONDS * pace))
    if _reaches(view, cat.x, height, CAT_REACH, trail):
        return True
    late = at + varied.bird_delay
    bird = body_at(chase.bird, late)
    trail = _trail(bird, _moved(chase.bird, late, SMEAR_SECONDS * pace))
    return _reaches(view, bird.x, bird.height + varied.bird_height, BIRD_REACH, trail)


def shown_between(
    chase: Chase, pace: float, varied: Variation, view: View
) -> tuple[Seconds, Seconds] | None:
    """From when the first animal enters the view until the last one has left it."""

    def visible(step: int) -> bool:
        return seen(chase, step * SEARCH_STEP, pace, varied, view)

    steps = round(SEARCHED_SECONDS / SEARCH_STEP)
    first = _first(visible, range(-steps, steps))
    if first is None:
        return None
    last = _first(visible, range(steps, -steps, -1))
    assert last is not None
    return first * SEARCH_STEP, (last + 1) * SEARCH_STEP


def _first(found: Callable[[int], bool], among: range) -> int | None:
    return next((n for n in among if found(n)), None)
