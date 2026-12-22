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

# Picked by eye on 720x1280 travel footage, until it read as rain landing on glass. Lengths
# are parts of the height, times are parts of the transition.
FIRST_LANDS, LAST_LANDS = 0.02, 0.74
RAIN_PICKS_UP = 0.62
SMALLEST, MOSTLY_SMALL = 0.07, 4.5
LARGE = 0.35
BITS_AROUND = 7
HITS_FOR, CREEPS_FOR = 0.016, 0.22
AT_THE_HIT = 0.72
PULLS_TOGETHER = 0.0035
SPREADS_FROM, SPREADS_UNTIL, SPREADS_LATE = 0.3, 0.92, 2.6
SETTLES_FROM = 0.72
RIM = 0.0075
RIM_BEND = 0.016
CLEAR_RIM, OPENS_BY = 0.001, 0.0065
SHADOW = 0.003
WAVE, WAVE_SPEED, WAVE_LASTS = 0.013, 0.5, 0.17
WAVE_BEND = 0.0032
NOWHERE = 1e-12


class Puddle(NamedTuple):
    x: float
    y: float
    radius: float
    lands: float
    turn: float


def _bits_round(large: Puddle, chance: np.random.Generator) -> list[Puddle]:
    return [
        Puddle(
            large.x + away * math.cos(turn),
            large.y + away * math.sin(turn),
            large.radius * chance.uniform(0.04, 0.13),
            large.lands + 0.01,
            turn,
        )
        for turn in chance.uniform(0, 2 * math.pi, chance.integers(3, BITS_AROUND + 1))
        for away in [large.radius * chance.uniform(1.15, 1.9)]
    ]


def _rain(count: int, size: float, seed: int, wide: float) -> list[Puddle]:
    chance = np.random.default_rng(seed)
    along = np.sort(chance.random(count)) ** RAIN_PICKS_UP
    lands = FIRST_LANDS + (LAST_LANDS - FIRST_LANDS) * along
    radii = size * (SMALLEST + (1 - SMALLEST) * chance.random(count) ** MOSTLY_SMALL)
    rain = [
        Puddle(
            chance.uniform(0, wide),
            chance.uniform(0, 1),
            float(radius),
            float(start),
            chance.uniform(0, 2 * math.pi),
        )
        for radius, start in zip(radii, lands, strict=True)
    ]
    large = [puddle for puddle in rain if puddle.radius > LARGE * size]
    return rain + [bit for puddle in large for bit in _bits_round(puddle, chance)]


class _Glass:
    def __init__(self, grid: Grid, on: Window) -> None:
        self.x, self.y = grid.x / on.height, grid.y / on.height
        self.cell = float(self.x[0, 1] - self.x[0, 0])
        self.wet = np.full(grid.x.shape, NOWHERE)
        self.waves = np.zeros(grid.x.shape)

    def _near(self, puddle: Puddle, reach: float) -> tuple[slice, slice]:
        def within(centre: float, start: float) -> slice:
            first, last = centre - reach - start, centre + reach - start
            return slice(
                max(0, int(first / self.cell)), max(0, int(last / self.cell) + 2)
            )

        return (
            within(puddle.y, float(self.y[0, 0])),
            within(puddle.x, float(self.x[0, 0])),
        )

    def add_puddle(self, puddle: Puddle, age: float) -> None:
        hit, crept = 1 - math.exp(-age / HITS_FOR), 1 - math.exp(-age / CREEPS_FOR)
        radius = puddle.radius * (AT_THE_HIT * hit + (1 - AT_THE_HIT) * crept)
        near = self._near(puddle, 1.3 * radius + 8 * PULLS_TOGETHER)
        across, down = self.x[near] - puddle.x, self.y[near] - puddle.y
        turn = np.arctan2(down, across) + puddle.turn
        outline = (
            1
            + 0.08 * np.sin(2 * turn)
            + 0.06 * np.sin(3 * turn + 2 * puddle.turn)
            + 0.035 * np.sin(7 * turn + 5 * puddle.turn)
        )
        depth = radius * outline - np.hypot(across, down)
        self.wet[near] += np.exp(np.clip(depth / PULLS_TOGETHER, -30, 60))

    def add_wave(self, puddle: Puddle, age: float) -> None:
        reached = WAVE_SPEED * age
        near = self._near(puddle, reached + 2 * WAVE)
        away = np.hypot(self.x[near] - puddle.x, self.y[near] - puddle.y)
        behind = (away - reached) / WAVE
        strength = min(1.0, puddle.radius / 0.02) * (1 - age / WAVE_LASTS) ** 2
        self.waves[near] += (
            strength * np.exp(-((behind / 0.9) ** 2)) * np.cos(2 * math.pi * behind)
        )

    def depth(self) -> Plane:
        inside = PULLS_TOGETHER * np.log(self.wet)
        dry = (inside <= 0).astype(np.uint8)
        cells = cv2.distanceTransform(dry, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        away = cv2.GaussianBlur(cells * self.cell, (0, 0), 1.5)
        near = np.clip(1 + inside / (2 * PULLS_TOGETHER), 0, 1)
        depth: Plane = near * inside + (1 - near) * -away
        return depth


def _on_the_glass(rain: list[Puddle], at: float, grid: Grid, on: Window) -> _Glass:
    glass = _Glass(grid, on)
    for puddle in rain:
        age = at - puddle.lands
        if age > 0:
            glass.add_puddle(puddle, age)
        if 0 < age < WAVE_LASTS:
            glass.add_wave(puddle, age)
    return glass


@transition(
    examples=[
        {},
        {"count": 40, "size": 0.12, "bend": 1},
        {"count": 600, "size": 0.04, "seed": 4, "shine": 0},
    ],
    length=1.5,
)
def drops(
    on: Window,
    count: Annotated[
        int,
        Field(
            ge=1,
            le=800,
            description="How many drops land, few at first, then more. Most are small.",
        ),
    ] = 320,
    size: Annotated[
        float,
        Field(
            ge=0.01,
            le=0.2,
            description="The radius of the largest puddles, of the height.",
        ),
    ] = 0.075,
    bend: Annotated[
        Fraction,
        Field(
            description="How strongly the rims and ripples of the water bend the picture."
        ),
    ] = 0.5,
    shine: Annotated[
        Fraction,
        Field(description="How strong the light and shadow on the rims are."),
    ] = 0.5,
    seed: Seed = 0,
) -> str:
    """Rain lands on the picture as on a glass floor seen from below: puddles of all sizes open where the drops hit, each showing the next shot, and join until it fills the frame. Place it with align."""
    rain = _rain(count, size, seed, on.width / on.height)

    def draw(grid: Grid, frame: int) -> Picture:
        at = progress(on, frame)
        glass = _on_the_glass(rain, at, grid, on)
        dry_depth = glass.depth()
        spread = float(smooth(SPREADS_FROM, SPREADS_UNTIL, at)) ** SPREADS_LATE
        furthest = max(0.0, -float(dry_depth.min())) + 2 * RIM
        depth = dry_depth + spread * furthest
        inside = np.clip(depth * on.height / 2 + 0.5, 0, 1) if at > 0 else 0 * depth
        moving = 1 - float(smooth(SETTLES_FROM, 1, at))
        from_rim = 1 - np.clip(depth / RIM, 0, 1)
        thick = RIM * np.sqrt(1 - from_rim**2)
        thick = cv2.GaussianBlur(thick, (0, 0), 0.0016 / glass.cell)
        rim_down, rim_across = np.gradient(thick, glass.cell)
        wave_down, wave_across = np.gradient(glass.waves * WAVE, glass.cell)
        rims, waves = 2 * bend * RIM_BEND * moving, 2 * bend * WAVE_BEND * moving
        across = inside * (rims * np.clip(rim_across, -2, 2) + waves * wave_across)
        down = inside * (rims * np.clip(rim_down, -2, 2) + waves * wave_down)
        lit = -0.5 * (rim_across + 0.12 * wave_across) - 0.86 * (
            rim_down + 0.12 * wave_down
        )
        light = 2 * shine * moving * inside
        beside = 0.3 * shine * moving * (at > 0) * (1 - inside)
        beside = beside * np.exp(np.minimum(depth, 0) / SHADOW)
        looked = grid.x + across * on.height, grid.y + down * on.height
        return Picture(
            under=Look("before", *looked),
            over=Look("next", *looked),
            over_share=smooth(CLEAR_RIM, OPENS_BY, depth),
            shade=0.3 * light * np.clip(-lit, 0, 1) + beside,
            shine=0.3 * light * np.clip(lit, 0, 1),
        )

    return warped(on, "drops", [count, size, bend, shine, seed], draw)
