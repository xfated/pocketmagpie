import math
from collections.abc import Sequence
from functools import lru_cache
from itertools import pairwise
from typing import Any, Literal, NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import smooth
from pocketmagpie.layers.magpie_assets import TAIL_SEGMENTS
from pocketmagpie.state import Seconds, UserError

Sits = Literal["looks", "pecks"]
Series = NDArray[np.float64]
BirdUnits = float

STEPS_A_SECOND = 960
RUN_UP: Seconds = 0.25
# The mock-up that was approved lands after 0.6 to 0.78 s and is gone about 0.6 s after
# take-off.
LONGEST_APPROACH: Seconds = 0.72
LONGEST_DEPARTURE: Seconds = 0.57
SHORTEST_APPROACH: Seconds = 0.45
STEADY_AT_THE_PERCH: Seconds = 0.3
SETTLES: Seconds = 0.42
SITS_AT_LEAST: Seconds = 0.7
SITS_LONGER_BY_UP_TO: Seconds = 0.45
GONE_BEFORE_THE_END: Seconds = 0.1
LOOKS_END_BEFORE_TAKEOFF: Seconds = 0.3
PECKS_END_BEFORE_TAKEOFF: Seconds = 0.4

OUTSIDE_WHEN_ENTERING = 90
OUTSIDE_WHEN_LEFT = 135
ABOVE_WHEN_LEFT = 90
CLEAR_OF_THE_TOP = 60
CLEAR_OF_THE_BOTTOM = 40
CEILING_BEND = 40.0
LOWEST_CEILING = 10.0

RESTING_PITCH = 20
BEATS_A_SECOND = 6.2
TAIL_LIMIT_PITCH = 7.0
TAIL_LIMIT_YAW = 9.0

# Seconds before touch-down, units behind and above the perch, in the flight of the
# mock-up that was approved, at 100 units to the bird.
APPROACH = (
    (1.1, 900, 370),
    (0.8, 640, 290),
    (0.55, 410, 135),
    (0.33, 225, -3),
    (0.16, 95, -40),
    (0.0, 0, 0),
)
TOUCHDOWN_SPEED = (60.0, 70.0)
# Seconds after push-off, units ahead of and above the perch, from the same mock-up.
DEPARTURE = (
    (0.0, 0, 0),
    (0.22, 120, 145),
    (0.48, 310, 345),
    (0.75, 560, 500),
    (1.0, 810, 610),
)
TAKEOFF_SPEED = (260.0, 330.0)


class Varied(NamedTuple):
    wing_phase: float
    beats: float
    glide: float
    breathing: float
    approach_heights: tuple[float, float, float]
    departure_heights: tuple[float, float, float]
    sits_longer: Seconds


def varied(seed: int) -> Varied:
    random = np.random.default_rng(seed)

    def near(spread: float, count: int = 1) -> list[float]:
        return [float(n) for n in random.uniform(-spread, spread, count)]

    [phase], [beats], [glide] = near(0.08), near(0.35), near(0.45)
    breathing = float(random.uniform(0, math.tau))
    a, b, c = near(14, 3)
    d, e, f = near(18, 3)
    longer = float(random.uniform(0, SITS_LONGER_BY_UP_TO))
    return Varied(
        phase,
        BEATS_A_SECOND + beats,
        1.9 + glide,
        breathing,
        (a, b, c),
        (d, e, f),
        longer,
    )


class Spline(NamedTuple):
    times: tuple[float, ...]
    values: tuple[float, ...]
    slopes: tuple[float, ...]


def spline(
    times: Sequence[float],
    values: Sequence[float],
    start: float | None = None,
    end: float | None = None,
) -> Spline:
    count = len(times)
    gaps = np.diff(times)
    rises = np.diff(values) / gaps
    left = np.zeros((count, count))
    right = np.zeros(count)
    for i in range(1, count - 1):
        left[i, i - 1 : i + 2] = gaps[i], 2 * (gaps[i - 1] + gaps[i]), gaps[i - 1]
        right[i] = 3 * (gaps[i] * rises[i - 1] + gaps[i - 1] * rises[i])
    for row, near, given, rise in (
        (0, 1, start, rises[0]),
        (count - 1, count - 2, end, rises[-1]),
    ):
        if given is None:
            left[row, row], left[row, near], right[row] = 2, 1, 3 * rise
        else:
            left[row, row], right[row] = 1, given
    slopes = np.linalg.solve(left, right)
    return Spline(tuple(times), tuple(values), tuple(float(n) for n in slopes))


def along(curve: Spline, at: Series) -> Series:
    times, values, slopes = (np.asarray(part, float) for part in curve)
    i = np.clip(np.searchsorted(times, at, "right") - 1, 0, len(times) - 2)
    gap = times[i + 1] - times[i]
    s = np.clip((at - times[i]) / gap, 0, 1)
    found = (
        values[i] * (2 * s**3 - 3 * s**2 + 1)
        + slopes[i] * gap * (s**3 - 2 * s**2 + s)
        + values[i + 1] * (3 * s**2 - 2 * s**3)
        + slopes[i + 1] * gap * (s**3 - s**2)
    )
    past = np.where(at < times[0], (at - times[0]) * slopes[0], 0)
    past += np.where(at > times[-1], (at - times[-1]) * slopes[-1], 0)
    return np.asarray(found + past)


class Leg(NamedTuple):
    forward: Spline
    up: Spline
    curve_seconds: Seconds
    seconds: Seconds
    lift: float
    lift_starts: Seconds
    lift_is_full: Seconds
    ceiling: float = math.inf


def _curve_time(leg: Leg, away: Series) -> Series:
    spare = leg.seconds - STEADY_AT_THE_PERCH
    if spare <= 0:
        return away
    hurry = (leg.curve_seconds - leg.seconds) / spare**2
    far = np.maximum(away - STEADY_AT_THE_PERCH, 0)
    eased = np.minimum(far, spare)
    return np.asarray(away + hurry * (eased**2 + 2 * spare * (far - eased)))


def flown(leg: Leg, seconds_from_perch: Series) -> tuple[Series, Series]:
    at = _curve_time(leg, seconds_from_perch)
    lift = leg.lift * smooth(leg.lift_starts, leg.lift_is_full, at)
    return along(leg.forward, at), _held_under(along(leg.up, at) + lift, leg.ceiling)


def _held_under(height: Series, ceiling: BirdUnits) -> Series:
    if math.isinf(ceiling):
        return height
    bend = min(CEILING_BEND, ceiling / 2)
    knee = ceiling - bend
    bent = knee + bend * np.tanh((height - knee) / bend)
    return np.asarray(np.where(height > knee, bent, height))


def _reaches(curve: Spline, distance: float) -> Seconds:
    low, high = 0.0, 1.0
    while along(curve, np.array(high)) < distance:
        high *= 2
    for _ in range(40):
        middle = (low + high) / 2
        low, high = (
            (middle, high)
            if along(curve, np.array(middle)) < distance
            else (low, middle)
        )
    return high


def _keys(
    rows: tuple[tuple[float, float, float], ...], heights: tuple[float, ...]
) -> tuple[list[float], list[float], list[float]]:
    ordered = sorted(rows)
    times = [float(row[0]) for row in ordered]
    forward = [float(row[1]) for row in ordered]
    up = [float(row[2]) for row in ordered]
    for i, height in enumerate(heights, 1):
        up[i] += height
    return times, forward, up


class Room(NamedTuple):
    side: BirdUnits
    above: BirdUnits
    below: BirdUnits


def _kept_in_the_picture(height: float, room: Room) -> float:
    lowest = CLEAR_OF_THE_BOTTOM - room.below
    highest = room.above - CLEAR_OF_THE_TOP
    if lowest > highest:
        return (lowest + highest) / 2
    return min(max(height, lowest), highest)


def _lifted(
    leg: Leg,
    room: Room,
    wanted: float | None,
    starts: Seconds,
    setting: Literal["from_y", "to_y"],
) -> Leg:
    crosses = _reaches(leg.forward, room.side)
    if crosses <= starts + 0.05:
        if wanted is None:
            return leg
        raise UserError(
            f"The magpie can't cross the edge at {setting}: the perch is too close to "
            f"that edge. Fix: leave {setting} unset, or use a perch farther from it"
        )
    natural = float(along(leg.up, np.array(crosses)))
    height = _kept_in_the_picture(natural, room) if wanted is None else wanted
    return leg._replace(lift=height - natural, lift_starts=starts, lift_is_full=crosses)


def _under_the_top(leg: Leg, room: Room) -> Leg:
    return leg._replace(ceiling=max(room.above, LOWEST_CEILING))


def approach(room: Room, from_height: float | None, variation: Varied) -> Leg:
    times, forward, up = _keys(APPROACH, variation.approach_heights[::-1])
    ahead = spline(times, forward, start=TOUCHDOWN_SPEED[0])
    height = spline(times, up, start=-TOUCHDOWN_SPEED[1])
    seconds = max(_reaches(ahead, room.side + OUTSIDE_WHEN_ENTERING), SHORTEST_APPROACH)
    leg = Leg(ahead, height, seconds, min(seconds, LONGEST_APPROACH), 0, 0, 1)
    return _under_the_top(
        _lifted(leg, room, from_height, APPROACH[-2][0], "from_y"), room
    )


def departure(room: Room, to_height: float | None, variation: Varied) -> Leg:
    times, forward, up = _keys(DEPARTURE, variation.departure_heights)
    ahead = spline(times, forward, start=TAKEOFF_SPEED[0])
    height = spline(times, up, start=TAKEOFF_SPEED[1])
    leg = Leg(ahead, height, 1, 1, 0, 0, 1)
    if to_height is not None:
        leg = _under_the_top(_lifted(leg, room, to_height, 0.05, "to_y"), room)
    past_the_side = _reaches(ahead, room.side + OUTSIDE_WHEN_LEFT)
    gone = _first_above(leg, room.above + ABOVE_WHEN_LEFT, past_the_side)
    return leg._replace(curve_seconds=gone, seconds=min(gone, LONGEST_DEPARTURE))


def _first_above(leg: Leg, height: float, before: Seconds) -> Seconds:
    at = np.arange(0, before, 1 / STEPS_A_SECOND)
    _, up = flown(leg._replace(curve_seconds=before, seconds=before), at)
    above = np.nonzero(up > height)[0]
    return float(at[above[0]]) if len(above) else before


class Plan(NamedTuple):
    approach: Leg
    departure: Leg | None
    leaves_at: Seconds | None
    turns_back: bool
    sits: Sits
    seed: int
    seconds: Seconds


def seconds_to_land(comes: Leg) -> Seconds:
    return comes.seconds + SETTLES


def seconds_to_leave(comes: Leg, goes: Leg) -> Seconds:
    return comes.seconds + SITS_AT_LEAST + goes.seconds + GONE_BEFORE_THE_END


def longest_to_leave(comes: Leg) -> Seconds:
    return comes.seconds + SITS_AT_LEAST + LONGEST_DEPARTURE + GONE_BEFORE_THE_END


def takeoff_time(comes: Leg, goes: Leg, seconds: Seconds, variation: Varied) -> Seconds:
    latest = seconds - goes.seconds - GONE_BEFORE_THE_END
    wanted = comes.seconds + SITS_AT_LEAST + variation.sits_longer
    return min(wanted, latest)


class Event(NamedTuple):
    kind: Literal["look", "flick", "peck"]
    at: Seconds
    yaw: float = 0
    pitch: float = 0


def events(sits: Sits, seed: int, lands: Seconds, until: Seconds) -> list[Event]:
    random = np.random.default_rng([seed, 1])

    def look(at: float) -> Event:
        side = 1 if random.random() < 0.5 else -1
        yaw = side * float(random.uniform(25, 45))
        return Event("look", at, yaw, float(random.uniform(-10, 8)))

    def soon(at: float, spread: float = 0.04) -> float:
        return at + float(random.uniform(-spread, spread))

    if sits == "pecks":
        found = [Event("peck", soon(lands + 0.24)), Event("peck", soon(lands + 0.56))]
        found.append(look(soon(lands + 0.9)))
    else:
        found = [look(soon(lands + 0.24)), Event("flick", soon(lands + 0.42))]
        found += [look(soon(lands + 0.57)), look(soon(lands + 0.86))]
    at = found[-1].at
    while at < until:
        at += float(random.uniform(0.3, 0.7))
        chosen = random.random()
        if sits == "pecks" and chosen < 0.5:
            found.append(Event("peck", at))
        elif chosen > 0.75:
            found.append(Event("flick", at))
        else:
            found.append(look(at))
    return found


def _spring(target: Series, hz: float, damping: float) -> Series:
    pull = (math.tau * hz) ** 2
    drag = 2 * damping * math.tau * hz
    step = 1 / STEPS_A_SECOND
    wanted = target.tolist()
    value, speed, found = wanted[0], 0.0, []
    for goal in wanted:
        speed += (pull * (goal - value) - drag * speed) * step
        value += speed * step
        found.append(value)
    return np.array(found)


class Moves[Value, Tails](NamedTuple):
    x: Value
    y: Value
    pitch: Value
    roll: Value
    yaw: Value
    arm: Value
    hand: Value
    flex: Value
    fold: Value
    tail_pitch: Tails
    tail_yaw: Tails
    fan: Value
    neck: Value
    head_pitch: Value
    head_yaw: Value
    legs: Value
    grip: Value


Track = Moves[Series, Series]
Pose = Moves[float, tuple[float, ...]]


def pose_at(plan: Plan, at: Seconds) -> Pose:
    track = simulated(plan)
    step = round((at + RUN_UP) * STEPS_A_SECOND)
    step = min(max(step, 0), len(track.x) - 1)

    def now(part: Series) -> Any:
        if part.ndim == 2:
            return tuple(float(n) for n in part[:, step])
        return float(part[step])

    return Pose(**{name: now(part) for name, part in track._asdict().items()})


@lru_cache(maxsize=4)
def simulated(plan: Plan) -> Track:
    variation = varied(plan.seed)
    steps = round((plan.seconds + RUN_UP) * STEPS_A_SECOND) + 2
    t = np.arange(steps) / STEPS_A_SECOND - RUN_UP
    lands = plan.approach.seconds
    never = plan.seconds + 100
    leaves = never if plan.leaves_at is None else plan.leaves_at
    perched = (t >= lands) & (t < leaves)
    in_the_air = (~perched).astype(float)

    def rises(start: float, end: float) -> Series:
        return np.asarray(smooth(start, end, t))

    def falls(start: float, end: float) -> Series:
        return np.asarray(1 - smooth(start, end, t))

    back, up = flown(plan.approach, np.maximum(lands - t, 0))
    x = np.where(t < lands, -back, 0.0)
    y = np.where(t < lands, up, 0.0)
    if plan.departure is not None:
        ahead, climb_to = flown(plan.departure, np.maximum(t - leaves, 0))
        way = -1 if plan.turns_back else 1
        x = np.where(t >= leaves, way * ahead, x)
        y = np.where(t >= leaves, climb_to, y)

    flare = rises(lands - 0.30, lands - 0.10) * falls(lands, lands + 0.09)
    crouch = rises(leaves - 0.17, leaves - 0.04) * falls(leaves - 0.02, leaves + 0.05)
    thrust = rises(leaves - 0.03, leaves + 0.05) * falls(leaves + 0.12, leaves + 0.5)
    fold = rises(lands + 0.05, lands + 0.20) - 0.16 * rises(
        lands + 0.20, lands + 0.28
    ) * falls(lands + 0.30, lands + 0.42)
    fold = fold * falls(leaves - 0.05, leaves + 0.02)

    speed_x, speed_y = np.gradient(x, t), np.gradient(y, t)
    climb = np.degrees(np.arctan2(speed_y, np.abs(speed_x) + 300))
    pitch = np.where(perched, RESTING_PITCH, np.clip(climb * 0.5 + 6, -18, 40))
    pitch = pitch * (1 - flare) + 58 * flare
    pitch = np.where((t >= lands) & (t < lands + 0.1), -4, pitch)
    pitch = pitch - 24 * crouch + 30 * thrust

    until = plan.seconds if plan.leaves_at is None else leaves
    happening = events(plan.sits, plan.seed, lands, until)
    if plan.leaves_at is not None:
        margin = {
            "peck": PECKS_END_BEFORE_TAKEOFF,
            "look": LOOKS_END_BEFORE_TAKEOFF,
            "flick": LOOKS_END_BEFORE_TAKEOFF,
        }
        happening = [e for e in happening if e.at <= leaves - margin[e.kind]]
        happening.append(Event("look", leaves - 0.22, 0, 4))
    for event in happening:
        if event.kind == "peck":
            pitch = np.where((t >= event.at) & (t < event.at + 0.15), -40, pitch)
    breathing = 1.5 * np.sin(t * 4.1 + variation.breathing) + 1.1 * np.sin(
        t * 7.3 + 2 * variation.breathing
    )
    pitch = _spring(pitch + perched * breathing, 4.0, 0.55)

    amplitude = 34 + 24 * flare + 22 * thrust
    rate = variation.beats + 1.8 * flare + 1.6 * thrust
    phase = np.cumsum(rate) / STEPS_A_SECOND

    def step_at(time: float) -> int:
        return min(max(round((time + RUN_UP) * STEPS_A_SECOND), 0), steps - 1)

    phase += 0.25 + variation.wing_phase - (phase[step_at(lands - 0.02)] % 1)
    if plan.leaves_at is not None:
        shift = (0.25 - phase[step_at(leaves)]) % 1
        phase = phase + np.where(t > leaves - 0.06, shift, 0)
    gliding = np.sin((t - lands) * math.tau * 1.05 + variation.glide)
    glide = np.clip((gliding - 0.35) * 4, 0, 1) * (1 - flare) * (1 - thrust)
    glide = glide * falls(lands - 0.42, lands - 0.34)
    wave = np.sin(math.tau * phase)
    rising = np.clip(0.5 + 0.5 * np.cos(math.tau * (phase - 0.02)), 0, 1)
    arm = (10 + 16 * flare + amplitude * wave) * (1 - glide) + 9 * glide
    lagging = np.sin(math.tau * (phase - 0.09))
    hand = (8 + 16 * flare + amplitude * 1.25 * lagging) * (1 - glide) + 15 * glide
    flex = (0.05 + 0.75 * rising**1.6 * (1 - 0.6 * flare)) * (1 - glide) + 0.12 * glide

    beat = -3.4 * np.cos(math.tau * (phase - 0.02)) * (1 - glide) * in_the_air
    y = y + beat * np.clip(np.abs(t - lands) / 0.12, 0, 1) * np.clip(
        np.abs(t - leaves) / 0.12, 0, 1
    )
    dip = _spring(
        np.where((t >= lands) & (t < lands + 0.05), -9.0, 0) - 10 * crouch, 5, 0.42
    )
    y = y + dip * rises(lands, lands + 0.02) * falls(leaves, leaves + 0.08)

    tail = -8 * flare - 12 * thrust
    tail = tail + np.where((t >= lands + 0.02) & (t < lands + 0.15), 24, 0)
    for event in happening:
        if event.kind == "flick":
            tail = tail + np.where((t >= event.at) & (t < event.at + 0.06), -26, 0)
            tail = tail + np.where(
                (t >= event.at + 0.06) & (t < event.at + 0.13), 16, 0
            )

    onward = 14.0
    yaw_keys = [(0.0, -14.0), (lands, 12.0)]
    if plan.leaves_at is not None and plan.turns_back:
        yaw_keys += [
            (leaves - 0.28, onward),
            (leaves - 0.03, 170.0),
            (leaves + 0.4, 188.0),
        ]
    elif plan.leaves_at is not None:
        yaw_keys += [(leaves, onward), (leaves + 0.4, -8.0)]
    yaw = np.full(steps, yaw_keys[0][1])
    for (start, first), (end, then) in pairwise(yaw_keys):
        yaw = yaw + (then - first) * rises(start, end)

    lift = np.gradient(_spring(beat, 6, 0.8), t) * in_the_air
    flying = 1 - rises(lands - 0.03, lands) * falls(leaves, leaves + 0.08)
    push = np.clip(-np.gradient(y, t), -500, 500) * flying
    root = _spring(
        pitch + _spring(tail, 4.6, 0.45) - 0.05 * lift,
        5.2,
        0.62,
    )
    before, sideways = root, yaw
    tail_pitch, tail_yaw = [root], [yaw]
    for i in range(TAIL_SEGMENTS):
        if i:
            behind = before - root - 0.006 * i * push
            bend = TAIL_LIMIT_PITCH * i
            tail_pitch.append(root + bend * np.tanh(behind / (9.0 * i)))
            swung = (sideways - yaw) / (12 * i)
            tail_yaw.append(yaw + TAIL_LIMIT_YAW * i * np.tanh(swung))
        before = _spring(before + 0.5, 7.0 - 0.6 * i, 0.6)
        sideways = _spring(sideways, 4.4 - 0.3 * i, 0.65)

    spread = 24 * flare + 20 * thrust + 3.5 * in_the_air
    spread = spread + 2.5 * np.clip(-wave, 0, 1) * in_the_air
    fan = np.maximum(_spring(spread, 6, 0.7), 0)

    head_yaw, head_pitch = np.zeros(steps), np.full(steps, 2.0)
    for event in happening:
        if event.kind == "look":
            turned = rises(event.at, event.at + 0.07)
            head_yaw = head_yaw * (1 - turned) + event.yaw * turned
            head_pitch = head_pitch * (1 - turned) + event.pitch * turned
        elif event.kind == "peck":
            down = rises(event.at, event.at + 0.08) * falls(
                event.at + 0.15, event.at + 0.26
            )
            head_pitch = head_pitch - 48 * down
    head_pitch = head_pitch * (1 - flare) - 20 * flare

    legs = np.clip(
        rises(lands - 0.24, lands - 0.1) * falls(leaves + 0.03, leaves + 0.2), 0, 1
    )
    grip = rises(lands - 0.09, lands) * falls(leaves, leaves + 0.06)
    banking = np.clip(-np.gradient(yaw, t) * 0.09, -22, 22) * in_the_air
    roll = _spring(banking, 3, 0.7)
    stretched = np.where(perched, 0.25, 1.0)
    stretched = stretched + np.where((t > leaves - 0.3) & (t < leaves), 0.9, 0)
    neck = _spring(stretched, 4, 0.7)

    return Track(
        x=x,
        y=y,
        pitch=pitch,
        roll=roll,
        yaw=yaw,
        arm=arm,
        hand=hand,
        flex=flex,
        fold=fold,
        tail_pitch=np.array(tail_pitch),
        tail_yaw=np.array(tail_yaw),
        fan=fan,
        neck=neck,
        head_pitch=head_pitch,
        head_yaw=head_yaw,
        legs=legs,
        grip=grip,
    )
