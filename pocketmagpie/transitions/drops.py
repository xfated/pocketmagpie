import math
from collections.abc import Iterator
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers.planes import Grid, Plane, progress, smooth
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 travel footage, until it read as rain on water. Lengths are parts
# of the height, times are parts of the transition.
FIRST_LANDS, LAST_LANDS = 0.14, 0.52
DRIZZLE_FROM, DRIZZLE_UNTIL = 0.02, 0.75
COVERED = 0.84
SETTLES_FROM = 0.62
SPREADS_LIKE = 1.25
RIPPLE_SPEED = 0.55
FALLS_FOR, FALLS_FROM = 0.13, 0.42
DROP_RADIUS = 0.011
RIPPLE_LENGTH, LENGTHENS = 0.026, 0.05
RINGS_BEHIND, RINGS_AHEAD = 1.9, 0.45
UNEVEN = 0.035
FADES_OVER = 0.3
DEEPEST_BEND = 0.02
EDGE = 0.022
SPLASH_LASTS = 0.24
SPLASH_DROPS = 18
FAR_SIZE = 0.45


class Drop(NamedTuple):
    x: float
    y: float
    lands: float
    size: float
    opens: bool


class Bead(NamedTuple):
    x: float
    y: float
    radius: float
    tall: float


class Ground(NamedTuple):
    wide: float
    top: float
    tilt: float

    def size_at(self, y: float) -> float:
        near = min(1.0, max(0.0, (y - self.top) / max(1 - self.top, 1e-6)))
        return self.tilt + (1 - self.tilt) * (FAR_SIZE + (1 - FAR_SIZE) * near)

    def away(self, x: Plane, y: Plane, drop: Drop) -> Plane:
        across, down = x - drop.x, (y - drop.y) / self.tilt
        # Water that already moves pushes a ring out of its circle.
        turn, start = np.arctan2(down, across), 40 * drop.x
        uneven = np.sin(3 * turn + start) + 0.6 * np.sin(5 * turn - 2 * start)
        distance: Plane = np.hypot(across, down) * (1 + UNEVEN * uneven)
        return distance


def _spread_out(
    chance: np.random.Generator, count: int, ground: Ground, taken: list[Drop]
) -> list[tuple[float, float]]:
    places = [(drop.x, drop.y) for drop in taken]
    for _ in range(count):
        tries = [
            (chance.uniform(0.04, 0.96) * ground.wide, chance.uniform(ground.top, 0.97))
            for _ in range(12)
        ]
        places.append(
            max(tries, key=lambda at: min(math.dist(at, other) for other in places))
        )
    return places[len(taken) :]


def _rain(
    first: Drop, count: int, drizzle: int, seed: int, ground: Ground
) -> list[Drop]:
    chance = np.random.default_rng(seed)
    others = count - 1
    gaps = np.sort(chance.uniform(FIRST_LANDS + 0.08, LAST_LANDS, others))
    opening = [
        Drop(x, y, float(lands), chance.uniform(0.55, 1.0), opens=True)
        for (x, y), lands in zip(
            _spread_out(chance, others, ground, [first]), gaps, strict=True
        )
    ]
    small = [
        Drop(
            chance.uniform(0, ground.wide),
            chance.uniform(ground.top, 1),
            chance.uniform(DRIZZLE_FROM, DRIZZLE_UNTIL),
            chance.uniform(0.2, 0.5),
            opens=False,
        )
        for _ in range(drizzle)
    ]
    return [first, *opening, *small]


def _speed_to_cover(rain: list[Drop], ground: Ground) -> float:
    down, across = np.mgrid[0:1:33j, 0 : ground.wide : 19j]
    needed = [
        ground.away(across, down, drop) / (COVERED - drop.lands) ** SPREADS_LIKE
        for drop in rain
        if drop.opens
    ]
    return float(np.min(needed, axis=0).max()) + EDGE


def _ripples(away: Plane, reached: float, drop: Drop, size: float) -> Plane:
    long = (RIPPLE_LENGTH + LENGTHENS * reached) * (0.5 + 0.5 * size)
    behind = (away - reached) / long
    around = np.where(behind > 0, behind / RINGS_AHEAD, behind / RINGS_BEHIND)
    height = drop.size * size * long / (1 + reached / FADES_OVER)
    ripples: Plane = height * np.exp(-(around**2)) * np.cos(2 * math.pi * behind)
    return ripples


def _falling(drop: Drop, at: float, size: float) -> Iterator[Bead]:
    before = (drop.lands - at) / FALLS_FOR
    if 0 < before <= 1:
        above = FALLS_FROM * (1 - (1 - before) ** 2)
        speed = 1 - before
        yield Bead(
            drop.x, drop.y - above, DROP_RADIUS * drop.size * size, 1.05 + 0.5 * speed
        )


def _splash(drop: Drop, at: float, strength: float, size: float) -> Iterator[Bead]:
    age = (at - drop.lands) / SPLASH_LASTS
    if not 0 < age < 1:
        return
    chance = np.random.default_rng(round(drop.x * 9973 + drop.y * 7919))
    for number in range(round(SPLASH_DROPS * strength) + 1):
        straight_up = number == 0
        turn = 2 * math.pi * (number + chance.uniform(-0.3, 0.3)) / SPLASH_DROPS
        lands_after = chance.uniform(0.45, 0.95)
        out = 0 if straight_up else chance.uniform(0.05, 0.13)
        high = chance.uniform(0.07, 0.1) if straight_up else chance.uniform(0.02, 0.06)
        along = age / lands_after
        if along >= 1:
            continue
        scale = size * drop.size * (0.5 + strength)
        yield Bead(
            drop.x + scale * out * along * math.cos(turn),
            drop.y
            + scale
            * (0.4 * out * along * math.sin(turn) - 4 * high * along * (1 - along)),
            size * drop.size * chance.uniform(0.0018, 0.005),
            1.1,
        )


class _Seen(NamedTuple):
    x: Plane
    y: Plane
    shade: Plane
    shine: Plane


def _through(bead: Bead, seen: _Seen, x: Plane, y: Plane, cell: float) -> _Seen:
    across, down = (x - bead.x) / bead.radius, (y - bead.y) / (bead.radius * bead.tall)
    away = np.hypot(across, down)
    inside = np.clip((1 - away) * bead.radius / cell + 0.5, 0, 1)
    # A drop is a lens: it shows a wide view of the scene, upside down.
    bent = 6 * bead.radius * away**2
    lit = np.exp(-((across + 0.35) ** 2 + (down + 0.4) ** 2) / 0.09)

    def mixed(outer: Plane, inner: Plane) -> Plane:
        both: Plane = outer * (1 - inside) + inner * inside
        return both

    return _Seen(
        mixed(seen.x, bead.x - across * bent),
        mixed(seen.y, bead.y - down * bent),
        mixed(seen.shade, 0.28 * np.clip(away, 0, 1) ** 3),
        mixed(seen.shine, 0.85 * lit),
    )


@transition(
    examples=[
        {},
        {"count": 1, "drizzle": 0, "tilt": 1, "ground": 0, "splash": 0},
        {"x": 0.3, "y": 0.6, "count": 8, "ripples": 1, "seed": 4},
    ],
    length=1.6,
)
def drops(
    on: Window,
    x: Annotated[
        Fraction,
        Field(
            description="Where the first drop lands, from the left. Put it on water or "
            "wet ground."
        ),
    ] = 0.45,
    y: Annotated[
        Fraction, Field(description="Where the first drop lands, from the top.")
    ] = 0.72,
    count: Annotated[
        int,
        Field(ge=1, le=12, description="How many drops open the next shot."),
    ] = 5,
    drizzle: Annotated[
        int,
        Field(
            ge=0,
            le=80,
            description="How many small drops land around them and only make ripples.",
        ),
    ] = 16,
    ground: Annotated[
        float,
        Field(
            ge=0,
            le=0.95,
            description="Where the water or ground starts, from the top edge. Drops "
            "land only below it.",
        ),
    ] = 0.5,
    tilt: Annotated[
        float,
        Field(
            ge=0.15,
            le=1,
            description="The height of a ring as a part of its width: 1 is ground seen "
            "from straight above, 0.3 ground seen from standing height.",
        ),
    ] = 0.4,
    ripples: Annotated[
        Fraction,
        Field(description="How strongly the rings bend and light the picture."),
    ] = 0.5,
    splash: Annotated[
        Fraction, Field(description="How much water jumps up where a drop lands.")
    ] = 0.5,
    seed: Seed = 0,
) -> str:
    """A raindrop falls and lands on the ground or water, and the next shot opens inside its spreading ring, rippling like a reflection. More drops land, their rings meet, and the water settles. Place it with align."""
    ground_seen = Ground(on.width / on.height, ground, tilt)
    first = Drop(x * ground_seen.wide, y, FIRST_LANDS, 1, opens=True)
    rain = _rain(first, count, drizzle, seed, ground_seen)
    opening_speed = _speed_to_cover(rain, ground_seen)

    def draw(grid: Grid, frame: int) -> Picture:
        at = progress(on, frame)
        across, down = grid.x / on.height, grid.y / on.height
        cell = float(down[1, 0] - down[0, 0])
        height, opened = np.zeros_like(across), np.zeros_like(across)
        beads: list[Bead] = []
        for drop in rain:
            size = ground_seen.size_at(drop.y)
            age = at - drop.lands
            if drop.opens:
                beads += _falling(drop, at, size)
                beads += _splash(drop, at, splash, size)
            if age <= 0:
                continue
            speed = opening_speed if drop.opens else RIPPLE_SPEED * size
            reached = speed * age**SPREADS_LIKE
            away = ground_seen.away(across, down, drop)
            height += _ripples(away, reached, drop, size)
            if drop.opens:
                opened = np.maximum(
                    opened, smooth(-EDGE, EDGE, reached - away) * smooth(0, 0.02, age)
                )
        rough = 2 * ripples * (1 - float(smooth(SETTLES_FROM, 1, at)))
        slope_down, slope_across = np.gradient(height, cell)
        slope_down = slope_down * tilt
        bent = DEEPEST_BEND * rough
        lit = rough * (-0.5 * slope_across - 0.86 * slope_down)
        seen = _Seen(
            across + bent * slope_across,
            down + bent * slope_down,
            np.clip(-lit, 0, 1) * 0.3,
            np.clip(lit, 0, 1) * 0.3,
        )
        for bead in beads:
            seen = _through(bead, seen, across, down, cell)
        looked = seen.x * on.height, seen.y * on.height
        return Picture(
            under=Look("before", *looked),
            over=Look("next", *looked),
            over_share=opened,
            shade=seen.shade,
            shine=seen.shine,
        )

    made_from = [x, y, count, drizzle, ground, tilt, ripples, splash, seed]
    return warped(on, "drops", made_from, draw)
