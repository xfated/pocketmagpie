import math
from typing import Annotated, Literal, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.layers.warp import Grid, Look, Picture, Plane, warped
from pocketmagpie.transitions.base import Window, transition

# Picked by eye on 720x1280 travel footage.
CURLED_AT, UNCURLS_AT = 0.34, 0.66
SPIN_EASE = 2.2
SOFT_DAWN = 0.22
NEARLY_FLAT = 1e-3
JOIN = 0.5
MIRRORED_REPEATS = 2


def _smooth(along: float) -> float:
    inside = min(1.0, max(0.0, along))
    return inside * inside * (3 - 2 * inside)


def _spun(progress: float) -> float:
    along = min(1.0, max(0.0, (progress - 0.1) / 0.8))
    rising, falling = math.pow(along, SPIN_EASE), math.pow(1 - along, SPIN_EASE)
    return rising / (rising + falling)


def _curled(progress: float) -> float:
    if progress < 0.5:
        return _smooth(progress / CURLED_AT)
    return 1 - _smooth((progress - UNCURLS_AT) / (1 - UNCURLS_AT))


class _Bent(NamedTuple):
    angle: Plane
    above_ground: Plane
    turn_of_a_side: float
    to_the_corner: float
    to_the_core: float


def _bent(grid: Grid, on: Window, curled: float, ground: float, radius: float) -> _Bent:
    turn = max(math.pi * math.sin(curled * math.pi / 2) ** 2, NEARLY_FLAT)
    side = on.width + (math.pi * radius - on.width) * curled
    bend = side / turn
    top = ground + (on.height / 2 - radius - ground) * curled
    centre = top + bend
    across, up = grid.x - on.width / 2, centre - grid.y
    corners = (math.hypot(on.width / 2, centre - y) for y in (0, on.height))
    lowest = max(corners) if centre < on.height else math.hypot(on.width / 2, centre)
    return _Bent(
        np.arctan2(across, up),
        np.hypot(across, up) - bend,
        turn,
        lowest - bend,
        min(bend, on.height - top),
    )


def _look(
    shot: Literal["before", "next"],
    bent: _Bent,
    angle: Plane,
    turned: float,
    ground: float,
    on: Window,
) -> Look:
    x = (0.5 + angle / bent.turn_of_a_side + turned) * on.width
    sky = ground - bent.above_ground / bent.to_the_corner * ground
    land = ground - bent.above_ground / bent.to_the_core * (on.height - ground)
    return Look(
        shot, x, np.clip(np.where(bent.above_ground > 0, sky, land), 0, on.height)
    )


def _next_share(angle: Plane, progress: float, turned: float) -> Plane:
    along = (progress - CURLED_AT) / (UNCURLS_AT - CURLED_AT)
    from_dawn = np.abs(_wrapped(angle - math.pi * (0.75 - turned))) / math.pi
    ahead = (along * (1 + SOFT_DAWN) - from_dawn) / SOFT_DAWN
    lit: Plane = np.clip(ahead, 0, 1)
    return lit * lit * (3 - 2 * lit)


def _wrapped(angle: Plane) -> Plane:
    wrapped: Plane = np.mod(angle + math.pi, 2 * math.pi) - math.pi
    return wrapped


@transition(
    examples=[
        {},
        {"horizon": 0.4, "next_horizon": 0.65, "size": 0.45},
        {"spin": -2, "size": 0.2},
    ],
    length=1.6,
)
def planet(
    on: Window,
    horizon: Annotated[
        float,
        Field(
            ge=0.1,
            le=0.9,
            description="The ground line of the shot before, from the top edge. What "
            "is below it becomes the planet, what is above it the sky around it.",
        ),
    ] = 0.5,
    next_horizon: Annotated[
        float, Field(ge=0.1, le=0.9, description="The ground line of the next shot.")
    ] = 0.5,
    size: Annotated[
        float,
        Field(
            ge=0.1,
            le=0.48,
            description="The planet's radius, of the frame's shorter side.",
        ),
    ] = 0.32,
    spin: Annotated[
        int,
        Field(
            ge=-3,
            le=3,
            description="Whole turns of the planet, clockwise; a minus turns it the "
            "other way, 0 keeps it still.",
        ),
    ] = 1,
) -> str:
    """The shot curls up into a tiny planet, which spins while the next shot comes round it, then unrolls flat. Best with a level horizon and open sky in both shots. Place it with align."""
    radius = size * min(on.width, on.height)

    def draw(grid: Grid, frame: int) -> Picture:
        progress = frame / max(1, on.frames - 1)
        crossed = _smooth((progress - CURLED_AT) / (UNCURLS_AT - CURLED_AT))
        ground = (horizon + (next_horizon - horizon) * crossed) * on.height
        bent = _bent(grid, on, _curled(progress), ground, radius)
        turned = -spin * _spun(progress) * MIRRORED_REPEATS % MIRRORED_REPEATS

        def look(shot: Literal["before", "next"], angle: Plane) -> Look:
            own = horizon if shot == "before" else next_horizon
            return _look(shot, bent, angle, turned, own * on.height, on)

        if CURLED_AT < progress < UNCURLS_AT:
            share = _next_share(bent.angle, progress, turned)
            return Picture(look("before", bent.angle), look("next", bent.angle), share)
        shot: Literal["before", "next"] = "before" if progress <= 0.5 else "next"
        round_the_back = bent.angle - np.sign(bent.angle) * 2 * math.pi
        from_the_back = np.clip((math.pi - np.abs(bent.angle)) / JOIN, 0, 1)
        joined = 0.5 * (1 - from_the_back**2 * (3 - 2 * from_the_back))
        return Picture(look(shot, bent.angle), look(shot, round_the_back), joined)

    return warped(on, "planet", [horizon, next_horizon, size, spin], draw)
