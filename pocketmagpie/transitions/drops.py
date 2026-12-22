import math
from typing import Annotated, NamedTuple

import cv2
import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers.planes import Grid, Plane, progress, smooth
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 travel footage. Clusters of small holes made a viewer uneasy, so
# only a few puddles open, far apart, and their rims are soft. Lengths are parts of the
# height, times are parts of the transition.
FIRST_LANDS, LAST_LANDS = 0.02, 0.27
SMALLEST_PUDDLE = 0.5
LARGEST_OF_THE_OTHERS = 0.75
PLACES_TRIED = 40
HITS_FOR = 0.05
FADES_IN_FOR = 0.16
SPREADS_FROM, SPREADS_UNTIL, SPREADS_LATE = 0.05, 0.92, 2.1
OTHERS_SPREAD = 0.55
PULLS_TOGETHER, PULLS_AT_LAST = 0.012, 0.05
SOFT_RIM, SOFT_AT_LAST = 0.022, 0.07
LEAST_OUTLINE = 0.86
RIM = 0.03
RIM_BEND = 0.022
WAVE, WAVE_SPEED, WAVE_LASTS = 0.02, 0.42, 0.24
WAVE_BEND = 0.008
DRIZZLE_WAVE = 0.85
CALM_CENTRE = 0.045
RIPPLES_AFTER = 0.06
SETTLES_FROM = 0.7
FAR_OUTSIDE = -30


class Drop(NamedTuple):
    x: float
    y: float
    radius: float
    lands: float
    turn: float


def _far_from(
    others: list[Drop], wide: float, chance: np.random.Generator
) -> tuple[float, float]:
    tried = chance.uniform((0.08 * wide, 0.06), (0.92 * wide, 0.94), (PLACES_TRIED, 2))
    away = [
        min(math.hypot(x - drop.x, y - drop.y) - drop.radius for drop in others)
        for x, y in tried
    ]
    x, y = tried[int(np.argmax(away))]
    return float(x), float(y)


def _puddles(
    first: tuple[float, float], count: int, size: float, seed: int, wide: float
) -> list[Drop]:
    chance = np.random.default_rng(seed)
    found = [Drop(*first, size, FIRST_LANDS, chance.uniform(0, 2 * math.pi))]
    for number in range(1, count):
        later = number / max(1, count - 1)
        share = (
            SMALLEST_PUDDLE
            + (LARGEST_OF_THE_OTHERS - SMALLEST_PUDDLE) * chance.random()
        )
        lands = FIRST_LANDS + (LAST_LANDS - FIRST_LANDS) * later**0.8
        place = _far_from(found, wide, chance)
        turn = chance.uniform(0, 2 * math.pi)
        found.append(Drop(*place, size * share, lands, turn))
    return found


def _drizzle(count: int, seed: int, wide: float) -> list[Drop]:
    chance = np.random.default_rng([seed, 1])
    return [
        Drop(chance.uniform(0, wide), chance.random(), 0, chance.uniform(0, 0.7), 0)
        for _ in range(count)
    ]


def _outline(turn: Plane, puddle: Drop) -> Plane:
    outline: Plane = (
        1
        + 0.07 * np.sin(2 * turn + puddle.turn)
        + 0.045 * np.sin(3 * turn + 2.3 * puddle.turn)
        + 0.02 * np.sin(5 * turn + 4.1 * puddle.turn)
    )
    return outline


class _Water(NamedTuple):
    depth: Plane
    opened: Plane


def _water(
    x: Plane, y: Plane, puddles: list[Drop], at: float, furthest: float
) -> _Water:
    late = float(smooth(0.2, SPREADS_UNTIL, at))
    pull = PULLS_TOGETHER + (PULLS_AT_LAST - PULLS_TOGETHER) * late
    along = min(1.0, max(0.0, (at - SPREADS_FROM) / (SPREADS_UNTIL - SPREADS_FROM)))
    wet = np.full(x.shape, math.exp(FAR_OUTSIDE))
    opened = np.zeros(x.shape)
    for puddle in puddles:
        age = at - puddle.lands
        if age <= 0:
            continue
        spread = furthest * along**SPREADS_LATE
        if puddle is not puddles[0]:
            spread *= OTHERS_SPREAD * float(smooth(0, 0.5, age))
        radius = puddle.radius * (1 - math.exp(-age / HITS_FOR)) + spread
        across, down = x - puddle.x, y - puddle.y
        outline = _outline(np.arctan2(down, across), puddle)
        depth = radius * outline - np.hypot(across, down)
        water = np.exp(np.clip(depth / pull, FAR_OUTSIDE, 60))
        wet += water
        opened += water * float(smooth(0, FADES_IN_FOR, age))
    return _Water(pull * np.log(wet), opened / wet)


def _waves(x: Plane, y: Plane, drops: list[Drop], at: float) -> Plane:
    waves = np.zeros(x.shape)
    for drop in drops:
        age = at - drop.lands
        if not 0 < age < WAVE_LASTS:
            continue
        away = np.hypot(x - drop.x, y - drop.y)
        behind = (away - WAVE_SPEED * age) / WAVE
        begins = float(smooth(0, RIPPLES_AFTER, age))
        strength = 1 if drop.radius else DRIZZLE_WAVE
        fades = strength * begins * (1 - age / WAVE_LASTS) ** 1.5
        ring = smooth(0, CALM_CENTRE, away) * np.exp(-(behind**2))
        waves += fades * ring * np.cos(2 * behind)
    return waves


@transition(
    examples=[
        {},
        {"x": 0.7, "y": 0.7, "count": 1, "size": 0.2, "drizzle": 0},
        {"count": 6, "drizzle": 60, "bend": 1, "shine": 0, "seed": 4},
    ],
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
    """Rain lands on the picture as on a glass floor seen from below: a few soft puddles open the next shot, spread wide and join into one pool that fills the frame, while small drops only ripple. Place it with align."""
    wide = on.width / on.height
    first = (x * wide, y)
    puddles = _puddles(first, count, size, seed, wide)
    falling = puddles + _drizzle(drizzle, seed, wide)
    corner = math.hypot(max(x, 1 - x) * wide, max(y, 1 - y))
    furthest = (corner + 2 * SOFT_AT_LAST) / LEAST_OUTLINE

    def draw(grid: Grid, frame: int) -> Picture:
        at = progress(on, frame)
        across, down = grid.x / on.height, grid.y / on.height
        cell = float(across[0, 1] - across[0, 0])
        depth, opened = _water(across, down, puddles, at, furthest)
        late = float(smooth(0.2, SPREADS_UNTIL, at))
        soft = SOFT_RIM + (SOFT_AT_LAST - SOFT_RIM) * late
        moving = 1 - float(smooth(SETTLES_FROM, 1, at))
        thick = RIM * smooth(-0.3 * RIM, RIM, depth) * (0.3 + 0.7 * opened)
        thick = cv2.GaussianBlur(thick, (0, 0), 0.003 / cell)
        rim_down, rim_across = np.gradient(thick, cell)
        wave_down, wave_across = np.gradient(
            WAVE * _waves(across, down, falling, at), cell
        )
        rims, waves = (2 * bend * each * moving for each in (RIM_BEND, WAVE_BEND))
        lit = -0.5 * (rim_across + 0.5 * wave_across) - 0.86 * (
            rim_down + 0.5 * wave_down
        )
        looked = (
            grid.x + (rims * rim_across + waves * wave_across) * on.height,
            grid.y + (rims * rim_down + waves * wave_down) * on.height,
        )
        return Picture(
            under=Look("before", *looked),
            over=Look("next", *looked),
            over_share=smooth(0, soft, depth) * opened,
            shine=0.3 * shine * moving * np.clip(lit, 0, 1),
        )

    return warped(on, "drops", [x, y, count, size, drizzle, bend, shine, seed], draw)
