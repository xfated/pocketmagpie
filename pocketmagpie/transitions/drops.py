import math
from typing import Annotated, Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers import smooth
from pocketmagpie.layers.planes import Grid, progress
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.order import Seed
from pocketmagpie.state import Seconds
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 travel footage. Clusters of small holes made a viewer uneasy, so
# only a few puddles open, far apart. Lengths are parts of the height.
FIRST_LANDS_AT, LAST_LANDS_AT = 0.02, 0.27
DRIZZLE_UNTIL = 0.75
SMALLEST_PUDDLE, LARGEST_OF_THE_OTHERS = 0.5, 0.75
PLACES_TRIED = 40
SPLASH_SECONDS, SPLASH_SLOWS = 0.12, 0.8
DRAWS_BACK_BY, DRAWS_BACK_FROM_SECONDS, DRAWN_BACK_AT_SECONDS = 0.1, 0.18, 0.4
FEEDS, FEEDS_FROM, FEEDS_UNTIL = 6, 0.17, 0.55
SMALLEST_FEED, LARGEST_FEED = 0.55, 0.85
FEEDS_AT_THE_EDGE = 0.72
FLOWS_FROM, FLOWS_UNTIL, FLOWS_FASTER = 0.03, 0.95, 2.1
OTHERS_FLOW = 0.55
PULLS_TOGETHER = 0.02
WOBBLES = ((2, 0.07), (3, 0.04), (5, 0.018), (7, 0.01))
WOBBLE_TURNS, WOBBLE_FADES_SECONDS = 9.0, 0.3
ROUND_SECONDS = 0.4
UNEVEN_GLASS, UNEVEN_OVER = 0.05, 0.338
EDGE = 0.005
RIM = 0.02
RIM_BEND = 0.02
RIM_SOFTNESS = 0.0022
TENSION = 0.0026
DAMPING = 0.00006
RIPPLE_HEIGHT = 0.0012
RIPPLE_BEND = 0.15
RIPPLE_LIGHT = 10
# Past this many e-foldings a ripple moves the picture by less than a thousandth of a pixel.
RIPPLES_FADED = 16
RIPPLES_CLEAR_SECONDS, RIPPLES_LAST_SECONDS = 0.13, 0.75
LARGE_DROP, SMALL_DROPS = 0.017, (0.008, 0.013)
SETTLES_FROM = 0.72
FAR_OUTSIDE = -30

type Surface = NDArray[Any]


class Drop(NamedTuple):
    x: float
    y: float
    width: float
    lands_at: float


class Puddle(NamedTuple):
    x: float
    y: float
    radius: float
    lands_at: float
    turn: float
    flow_share: float


def _farthest_place(
    others: list[Puddle], wide: float, chance: np.random.Generator
) -> tuple[float, float]:
    tried = chance.uniform((0.08 * wide, 0.06), (0.92 * wide, 0.94), (PLACES_TRIED, 2))
    away = [
        min(math.hypot(x - each.x, y - each.y) - each.radius for each in others)
        for x, y in tried
    ]
    x, y = tried[int(np.argmax(away))]
    return float(x), float(y)


def _puddles(
    first: tuple[float, float], count: int, size: float, seed: int, wide: float
) -> list[Puddle]:
    chance = np.random.default_rng(seed)
    found = [Puddle(*first, size, FIRST_LANDS_AT, chance.uniform(0, 2 * math.pi), 1)]
    for number in range(1, count):
        later = number / (count - 1)
        share = (
            SMALLEST_PUDDLE
            + (LARGEST_OF_THE_OTHERS - SMALLEST_PUDDLE) * chance.random()
        )
        lands = FIRST_LANDS_AT + (LAST_LANDS_AT - FIRST_LANDS_AT) * later**0.8
        place = _farthest_place(found, wide, chance)
        turn = chance.uniform(0, 2 * math.pi)
        found.append(Puddle(*place, size * share, lands, turn, OTHERS_FLOW))
    return found


def _flowed(puddle: Puddle, at: float, furthest: float) -> float:
    since = max(FLOWS_FROM, puddle.lands_at)
    along = min(1.0, max(0.0, (at - since) / (FLOWS_UNTIL - since)))
    return puddle.flow_share * furthest * math.pow(along, FLOWS_FASTER)


def _feeds(fed: Puddle, seed: int, length: Seconds, furthest: float) -> list[Puddle]:
    chance = np.random.default_rng([seed, 3])
    turn = fed.turn
    found = []
    for number in range(FEEDS):
        later = (number + 0.6 * chance.random()) / FEEDS
        lands = FEEDS_FROM + (FEEDS_UNTIL - FEEDS_FROM) * later
        turn += math.pi * (3 - math.sqrt(5)) + chance.uniform(-0.5, 0.5)
        spread = fed.radius * _splashed((lands - fed.lands_at) * length)
        away = FEEDS_AT_THE_EDGE * (spread + _flowed(fed, lands, furthest))
        size = fed.radius * chance.uniform(SMALLEST_FEED, LARGEST_FEED)
        x, y = fed.x + away * math.cos(turn), fed.y + away * math.sin(turn)
        found.append(Puddle(x, y, size, lands, turn, OTHERS_FLOW))
    return found


def _drizzle(count: int, seed: int, wide: float) -> list[Drop]:
    chance = np.random.default_rng([seed, 1])
    return [
        Drop(
            chance.uniform(0, wide),
            chance.random(),
            chance.uniform(*SMALL_DROPS),
            chance.uniform(0, DRIZZLE_UNTIL),
        )
        for _ in range(count)
    ]


def _glass(x: Surface, y: Surface, seed: int) -> Surface:
    chance = np.random.default_rng([seed, 2])
    bumps = np.zeros_like(x)
    for number in range(1, 7):
        turn, phase = chance.uniform(0, 2 * math.pi, 2)
        fine = (0.5 + 0.35 * number) / UNEVEN_OVER
        along = fine * (x * math.cos(turn) + y * math.sin(turn))
        bumps += np.sin(2 * math.pi * along + phase) / number**0.7
    uneven: Surface = UNEVEN_GLASS * bumps / 3.6
    return uneven


def _outline(turn: Surface, age: Seconds, puddle: Puddle) -> Surface:
    outline = np.ones_like(turn)
    settles = 0.5 + 0.5 * math.exp(-age / WOBBLE_FADES_SECONDS)
    uneven = float(smooth(0, ROUND_SECONDS, age)) * settles
    for lobes, height in WOBBLES:
        swing = 0.6 + 0.4 * math.cos(WOBBLE_TURNS * age * (lobes / 2) ** 1.5)
        lean = lobes * turn + lobes**2 * puddle.turn
        outline += height * uneven * swing * np.sin(lean)
    return outline


def _splashed(age: Seconds) -> float:
    out = 1 - math.exp(-math.pow(age / SPLASH_SECONDS, SPLASH_SLOWS))
    drawn_back = float(smooth(DRAWS_BACK_FROM_SECONDS, DRAWN_BACK_AT_SECONDS, age))
    return out * (1 - DRAWS_BACK_BY * drawn_back)


def _depth(
    x: Surface,
    y: Surface,
    puddles: list[Puddle],
    at: float,
    length: Seconds,
    furthest: float,
) -> Surface:
    wet = np.full_like(x, math.exp(FAR_OUTSIDE))
    for puddle in puddles:
        age = (at - puddle.lands_at) * length
        if age <= 0:
            continue
        across, down = x - puddle.x, y - puddle.y
        outline = _outline(np.arctan2(down, across), age, puddle)
        reach = puddle.radius * _splashed(age) * outline + _flowed(puddle, at, furthest)
        depth = reach - np.hypot(across, down)
        wet += np.exp(np.clip(depth / PULLS_TOGETHER, FAR_OUTSIDE, 60))
    joined: Surface = PULLS_TOGETHER * np.log(wet)
    return joined


# Capillary waves after a point impact: at r and t the wave number is 4r^2 / (9 s t^2), for a
# surface tension s, so the fine waves run ahead.
def _ripple_reach(drop: Drop, age: Seconds) -> float:
    faded_by_fineness = 2 * DAMPING * age + drop.width**2 / 2
    finest_seen = math.sqrt(RIPPLES_FADED / faded_by_fineness)
    return 1.5 * age * math.sqrt(TENSION * finest_seen)


def _near(x: Surface, y: Surface, drop: Drop, reach: float) -> tuple[slice, slice]:
    rows, columns = (
        slice(*np.searchsorted(line, [centre - reach, centre + reach]))
        for line, centre in ((y[:, 0], drop.y), (x[0], drop.x))
    )
    return rows, columns


def _ripples(
    x: Surface, y: Surface, drops: list[Drop], at: float, length: Seconds
) -> Surface:
    height = np.zeros_like(x)
    for drop in drops:
        age = (at - drop.lands_at) * length
        if not 0 < age < RIPPLES_LAST_SECONDS:
            continue
        near = _near(x, y, drop, _ripple_reach(drop, age))
        away = np.hypot(x[near] - drop.x, y[near] - drop.y)
        fineness = 4 * away**2 / (9 * TENSION * age**2)
        damped = 2 * DAMPING * fineness**2 * age + (fineness * drop.width) ** 2 / 2
        begins = float(smooth(0, RIPPLES_CLEAR_SECONDS, age))
        fades = begins * (1 - age / RIPPLES_LAST_SECONDS)
        strength = 2 * fades * (drop.width / LARGE_DROP) * away / age
        height[near] += strength * np.exp(-damped) * np.cos(fineness * away / 3)
    return RIPPLE_HEIGHT * height


@transition(
    examples=[
        {},
        {"x": 0.7, "y": 0.7, "count": 1, "size": 0.2, "drizzle": 0},
        {"count": 6, "drizzle": 60, "bend": 1, "shine": 0, "seed": 4},
    ],
    version=2,
    length=1.5,
)
def drops(
    on: Window,
    x: Annotated[
        Fraction,
        Field(description="Where the first and largest puddle opens, from the left."),
    ] = 0.42,
    y: Annotated[
        Fraction, Field(description="Where the first puddle opens, from the top.")
    ] = 0.4,
    count: Annotated[
        int,
        Field(
            ge=1,
            le=8,
            description="How many puddles open the next shot. They land far apart and "
            "soon join. 1 opens a single one.",
        ),
    ] = 3,
    size: Annotated[
        float,
        Field(
            ge=0.03,
            le=0.3,
            description="The radius of the first puddle just after it lands, of the "
            "height. The others are smaller.",
        ),
    ] = 0.12,
    drizzle: Annotated[
        int,
        Field(
            ge=0,
            le=100,
            description="How many small drops land too. They only make a clear ripple "
            "that fades, and never open the next shot.",
        ),
    ] = 18,
    bend: Annotated[
        Fraction,
        Field(description="How strongly the rims and ripples bend the picture."),
    ] = 0.5,
    shine: Annotated[
        Fraction, Field(description="How bright the light on the rims and ripples is.")
    ] = 0.4,
    seed: Seed = 0,
) -> str:
    """Rain lands on the picture as on a glass floor seen from below: a few puddles spread from where they land and open the next shot, more drops land in the first one and nudge its edge, and they join into one pool that fills the frame, while small drops only ripple. Place it with align."""
    wide, length = on.width / on.height, on.frames / on.fps
    first = (x * wide, y)
    puddles = _puddles(first, count, size, seed, wide)
    corner = math.hypot(max(x, 1 - x) * wide, max(y, 1 - y))
    furthest = corner + UNEVEN_GLASS + RIM
    puddles += _feeds(puddles[0], seed, length, furthest)
    falling = [Drop(each.x, each.y, LARGE_DROP, each.lands_at) for each in puddles]
    falling += _drizzle(drizzle, seed, wide)

    def draw(grid: Grid, frame: int) -> Picture:
        at = progress(on, frame)
        # Sines of single floats take half the time, and are fine enough for a bend.
        across, down = (
            np.asarray(each / on.height, np.float32) for each in (grid.x, grid.y)
        )
        cell = float(across[0, 1] - across[0, 0])
        depth = _depth(across, down, puddles, at, length, furthest)
        flowing = float(smooth(FLOWS_FROM, 0.4, at))
        depth = depth + (0.1 + 0.9 * flowing) * _glass(across, down, seed)
        moving = 1 - float(smooth(SETTLES_FROM, 1, at))
        inward = 1 - np.clip(depth / RIM, 0, 1)
        rim = RIM * np.sqrt(1 - inward**2)
        smooth_rim = cv2.GaussianBlur(rim, (0, 0), RIM_SOFTNESS / cell)
        rim_down, rim_across = np.gradient(smooth_rim, cell)
        ripple = _ripples(across, down, falling, at, length)
        ripple_down, ripple_across = np.gradient(ripple, cell)
        rim_pull, ripple_pull = (
            2 * bend * each * moving for each in (RIM_BEND, RIPPLE_BEND)
        )
        slope_across = rim_across + RIPPLE_LIGHT * ripple_across
        slope_down = rim_down + RIPPLE_LIGHT * ripple_down
        lit = -0.5 * slope_across - 0.86 * slope_down
        looked = (
            grid.x + (rim_pull * rim_across + ripple_pull * ripple_across) * on.height,
            grid.y + (rim_pull * rim_down + ripple_pull * ripple_down) * on.height,
        )
        return Picture(
            under=Look("before", *looked),
            over=Look("next", *looked),
            over_share=smooth(0, EDGE, depth),
            shine=0.5 * shine * moving * np.clip(lit, 0, 1) ** 1.5,
        )

    return warped(on, "drops", [x, y, count, size, drizzle, bend, shine, seed], draw)
