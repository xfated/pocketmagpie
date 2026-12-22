import math
from typing import Annotated, NamedTuple

import cv2
import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers.warp import Grid, Look, Picture, Plane, warped
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 1080x1920 travel footage, until it read as rain on a window. Lengths are
# parts of the height, times are parts of the transition.
LAST_LANDS = 0.6
RAIN_PICKS_UP = 0.55
MOSTLY_SMALL = 3.5
SMALLEST = 0.14
SPLASH = 0.035
NECK = 0.0028
STREAK_APART = 0.035
STREAK_WIDTH = 0.3
STREAK_THINS_OVER = 5
SPREADS_FROM, SPREADS_UNTIL = 0.26, 0.86
SPREADS_SLOWLY_AT_FIRST = 1.8
SPREADS_SOFTLY = 0.07
SETTLES = 0.68
RIM = 0.012
SOFTENED = 0.0022
DEEPEST_BEND = 0.035
STEEPEST = 2.5
REACH = 5
NOWHERE = 1e-12


class Drop(NamedTuple):
    x: float
    y: float
    radius: float
    lands: float
    runs_after: float
    speed: float
    turn: float


def _smooth(low: float, high: float, at: float) -> float:
    along = min(1.0, max(0.0, (at - low) / (high - low)))
    return along * along * (3 - 2 * along)


def _rain(
    count: int, size: float, running: float, seed: int, wide: float
) -> list[Drop]:
    chance = np.random.default_rng(seed)
    lands = LAST_LANDS * np.sort(chance.random(count)) ** RAIN_PICKS_UP
    radii = size * (SMALLEST + (1 - SMALLEST) * chance.random(count) ** MOSTLY_SMALL)
    runs_from = np.quantile(radii, 1 - 0.3 * running) if running else math.inf
    fallen = [
        Drop(
            x=chance.uniform(0, wide),
            y=chance.uniform(0, 1),
            radius=float(radius),
            lands=float(start),
            runs_after=chance.uniform(0.03, 0.12) if radius >= runs_from else math.inf,
            speed=chance.uniform(1.6, 3.2),
            turn=chance.uniform(0, 2 * math.pi),
        )
        for radius, start in zip(radii, lands, strict=True)
    ]
    streaks = round(running * wide / STREAK_APART)
    from_the_top = [
        Drop(
            x=(number + chance.uniform(0.1, 0.9)) * wide / streaks,
            y=-0.03,
            radius=size * chance.uniform(0.4, 0.8),
            lands=chance.uniform(0.2, 0.55),
            runs_after=0,
            speed=chance.uniform(2.6, 4.6),
            turn=chance.uniform(0, 2 * math.pi),
        )
        for number in range(streaks)
    ]
    return [*fallen, *from_the_top]


def _fallen_by(drop: Drop, age: float) -> float:
    running = max(0.0, age - drop.runs_after)
    # Water on glass sticks, then slips.
    slipping = running + 0.022 * math.sin(38 * running + drop.turn) * min(
        1, 12 * running
    )
    return drop.speed * math.pow(max(0.0, slipping), 1.35)


def _path(drop: Drop, y: Plane | float) -> Plane:
    bends = np.sin(11 * np.asarray(y) + drop.turn) - math.sin(11 * drop.y + drop.turn)
    wiggles = np.sin(31 * np.asarray(y) + 2 * drop.turn) - math.sin(
        31 * drop.y + 2 * drop.turn
    )
    path: Plane = drop.x + 0.3 * drop.radius * bends + 0.09 * drop.radius * wiggles
    return path


class _Glass:
    def __init__(self, grid: Grid, on: Window) -> None:
        self.x, self.y = grid.x / on.height, grid.y / on.height
        self.cell = float(self.x[0, 1] - self.x[0, 0])
        self.wet = np.full(grid.x.shape, NOWHERE)

    def _around(
        self, left: float, right: float, top: float, bottom: float
    ) -> tuple[slice, slice]:
        def within(low: float, high: float, start: float) -> slice:
            return slice(
                max(0, int((low - start) / self.cell)),
                max(0, int((high - start) / self.cell) + 2),
            )

        return (
            within(top, bottom, float(self.y[0, 0])),
            within(left, right, float(self.x[0, 0])),
        )

    def add_drop(
        self, x: float, y: float, radius: float, tall: float, turn: float
    ) -> None:
        reach = radius * tall * 1.3 + REACH * NECK
        near = self._around(x - reach, x + reach, y - reach, y + reach)
        across, down = self.x[near] - x, self.y[near] - y
        # A running drop is heavy at the bottom and thin at the top.
        down = np.where(down < 0, down / tall, down)
        angle = np.arctan2(down, across)
        outline = (
            1 + 0.1 * np.sin(2 * angle + turn) + 0.05 * np.sin(3 * angle + 3 * turn)
        )
        self._pour(near, radius * outline - np.hypot(across, down))

    def add_streak(self, drop: Drop, bottom: float, width: float) -> None:
        reach = 2 * drop.radius + REACH * NECK
        near = self._around(drop.x - reach, drop.x + reach, drop.y, bottom)
        across, down = self.x[near], self.y[near]
        # A streak breaks up into beads behind the drop.
        beaded = 0.55 + 0.75 * np.sin(95 * down + 5 * drop.turn) * np.sin(
            37 * down + drop.turn
        )
        thinned = np.clip((down - drop.y) / (STREAK_THINS_OVER * drop.radius), 0, 1)
        half = width * thinned * beaded**2
        self._pour(near, half - np.abs(across - _path(drop, down)))

    def _pour(self, near: tuple[slice, slice], depth: Plane) -> None:
        self.wet[near] += np.exp(np.clip(depth / NECK, -30, 60))

    def depth(self) -> Plane:
        exact = NECK * np.log(self.wet)
        dry = (exact <= 0).astype(np.uint8)
        cells = cv2.distanceTransform(dry, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        away = cv2.GaussianBlur(cells * self.cell, (0, 0), 1.2)
        near = np.clip(1 + exact / (2 * NECK), 0, 1)
        depth: Plane = near * exact + (1 - near) * -away
        return depth


def _wet_depth(rain: list[Drop], progress: float, grid: Grid, on: Window) -> Plane:
    glass = _Glass(grid, on)
    for drop in rain:
        age = progress - drop.lands
        if age <= 0:
            continue
        fallen = _fallen_by(drop, age)
        head = drop.y + fallen
        landed = 1 - math.exp(-age / SPLASH)
        radius = drop.radius * landed * (1 + 0.25 * math.exp(-age / SPLASH) * landed)
        if fallen > drop.radius:
            glass.add_streak(drop, min(head, 1.1), drop.radius * STREAK_WIDTH)
        if head - radius < 1:
            tall = 1.05 + min(1.2, 1.5 * fallen)
            glass.add_drop(float(_path(drop, head)), head, radius, tall, drop.turn)
    return glass.depth()


@transition(
    examples=[
        {},
        {"count": 60, "size": 0.05, "bend": 1},
        {"count": 300, "running": 0, "seed": 4, "shine": 0},
    ],
    length=1.4,
)
def drops(
    on: Window,
    count: Annotated[
        int,
        Field(
            ge=1, le=600, description="How many drops land, few at first, then more."
        ),
    ] = 420,
    size: Annotated[
        float,
        Field(
            ge=0.01,
            le=0.1,
            description="The radius of the largest drops, of the height. Most are "
            "much smaller.",
        ),
    ] = 0.022,
    running: Annotated[
        Fraction,
        Field(
            description="How much water runs down the glass and leaves streaks. With "
            "0 every drop stays where it lands."
        ),
    ] = 0.6,
    bend: Annotated[
        Fraction,
        Field(description="How strongly the water bends the view, like a lens."),
    ] = 0.6,
    shine: Annotated[
        Fraction,
        Field(
            description="How strong the light and shadow on the water are. 0 is none."
        ),
    ] = 0.6,
    seed: Seed = 0,
) -> str:
    """Rain on glass: small drops land on the shot, the big ones run down and leave streaks, and the view behind the wet glass melts into the next shot, first inside the water. Place it with align."""
    rain = _rain(count, size, running, seed, on.width / on.height)

    def draw(grid: Grid, frame: int) -> Picture:
        progress = frame / max(1, on.frames - 1)
        depth = _wet_depth(rain, progress, grid, on)
        away = np.maximum(-depth, 0)
        spread = (
            _smooth(SPREADS_FROM, SPREADS_UNTIL, progress) ** SPREADS_SLOWLY_AT_FIRST
        )
        reached = spread * (float(away.max()) + SPREADS_SOFTLY) - away
        changed = np.clip(reached / SPREADS_SOFTLY, 0, 1)
        fading = 1 - _smooth(SETTLES, 1, progress)
        from_rim = 1 - np.clip(depth / RIM, 0, 1)
        cell = float(grid.y[1, 0] - grid.y[0, 0]) / on.height
        thick = cv2.GaussianBlur(
            RIM * np.sqrt(1 - from_rim**2), (0, 0), SOFTENED / cell
        )
        down, across = np.gradient(thick, cell)
        steep = np.maximum(np.hypot(across, down) / STEEPEST, 1)
        across, down = across / steep, down / steep
        moved = bend * DEEPEST_BEND * on.height * fading
        towards_light = -0.45 * across - 0.89 * down
        inside = np.clip(depth * on.height / 2 + 0.5, 0, 1)
        beside = np.exp(-away / 0.004) * (progress > 0)
        light = shine * fading
        bent = grid.x + across * moved * inside, grid.y + down * moved * inside
        return Picture(
            under=Look("before", *bent),
            over=Look("next", *bent),
            over_share=changed * changed * (3 - 2 * changed),
            shade=light
            * np.where(depth > 0, 0.35 * np.clip(-towards_light, 0, 1), 0.18 * beside),
            shine=light * inside * 0.6 * np.clip(towards_light - 0.5, 0, 1),
        )

    return warped(on, "drops", [count, size, running, bend, shine, seed], draw)
