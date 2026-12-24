import math
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import NamedTuple

import numpy as np

from pocketmagpie.layers import cached_layer
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers import tear as torn
from pocketmagpie.layers.paper import Edge, Point, Rip

VERSION = 1
# Picked by eye on 1080x1920 travel footage.
SHADOW_SIZE = 0.012
UNEVEN = 0.16
LEAST_OFFSET = 0.5
RIM_AS_IT_SETTLES = (1.0, 0.55, 0.25)
FIRST_STRIP_EDGE = 40


class Strip(NamedTuple):
    left: int
    width: int
    rest: float
    from_below: bool
    alpha: Path
    rims: tuple[Path, ...]
    shadow: Path | None


class Strips(NamedTuple):
    lowest_first: list[Strip]
    extended: int
    travel: float
    height: int
    margin: int
    fall: tuple[int, int]


def _borders(width: int, count: int, seed: int) -> list[float]:
    shares = 1 + UNEVEN * np.random.default_rng(seed % 2**32).uniform(-1, 1, count)
    return [0.0, *(np.cumsum(shares) / shares.sum() * width).tolist()]


def _lap(rip: Rip) -> float:
    return (1.6 * drawing.DEPTH * rip.rough + 2 * drawing.JAG) * rip.height + 2


def _travel(rip: Rip, offset: float) -> float:
    past_the_frame = 1.07 + 2 * offset + 0.1 * rip.rough + 5 * rip.rim
    return past_the_frame * rip.height + 10


def _edges(
    rip: Rip,
    left: float,
    right: float,
    extended: int,
    frame: tuple[int, int],
    number: int,
) -> tuple[Edge, ...]:
    width, height = frame
    middle, centre = (left + right) / 2, height / 2
    reaching = height / 2 + extended + drawing.reach_of_a_tear(rip)
    across = (right - left) / 2 + drawing.reach_of_a_tear(rip)
    lines: list[tuple[Point, Point, Point, float, bool]] = [
        ((left, centre), (0.0, 1.0), (1.0, 0.0), reaching, left > 0),
        ((right, centre), (0.0, 1.0), (-1.0, 0.0), reaching, right < width),
        ((middle, -extended), (1.0, 0.0), (0.0, 1.0), across, True),
        ((middle, height + extended), (1.0, 0.0), (0.0, -1.0), across, True),
    ]
    first = FIRST_STRIP_EDGE + 4 * number
    return tuple(
        Edge(origin, along, into, length, True, first + side)
        for side, (origin, along, into, length, is_torn) in enumerate(lines)
        if is_torn
    )


def cut_strips(
    rip: Rip,
    rim_colour: drawing.Bgr,
    shadow: float,
    offset: float,
    count: int,
    frame: tuple[int, int],
    fps: float,
    cache_folder: Path,
) -> Strips:
    width, height = frame
    size = SHADOW_SIZE * rip.height
    margin = 2 * math.ceil(drawing.shadow_room(size) / 2) if shadow else 0
    fall_x, fall_y = drawing.shadow_fall(size)
    reach = math.ceil(drawing.reach_of_a_tear(rip))
    out_of_line = offset * rip.height
    extended = 2 * math.ceil((out_of_line + reach) / 2)
    tall = height + 2 * (extended + reach)
    borders = _borders(width, count, rip.seed)
    chance = np.random.default_rng([rip.seed % 2**32, count])
    order = chance.permutation(count).tolist()
    distances = chance.uniform(LEAST_OFFSET, 1, count) * out_of_line

    def saved(
        made_from: object,
        draw: Callable[[], np.ndarray],
        still: tuple[int, int],
        pixels: str,
    ) -> Path:
        return cached_layer(
            "strips",
            [made_from, still, fps, VERSION],
            (draw().tobytes() for _ in range(1)),
            still,
            fps,
            cache_folder,
            pixels,
        )

    def strip(arrival: int, number: int) -> Strip:
        left, right = borders[number], borders[number + 1]
        outer_left = left - _lap(rip) if number else 0.0
        outer_right = right + _lap(rip) if number < count - 1 else float(width)
        box_left = max(0, math.floor(outer_left) - reach)
        box_right = min(width, math.ceil(outer_right) + reach)
        box_width = 2 * math.ceil((box_right - box_left) / 2)
        box_left = min(box_left, width - box_width)
        box = (box_left, -extended - reach, box_width, tall)
        edges = _edges(rip, outer_left, outer_right, extended, frame, number)

        @cache
        def masks(rim: float) -> torn.Masks:
            return torn.masks_of(rip._replace(rim=rim), edges, "whole", box)

        made_from = [rip, edges, box]
        still = (box[2], tall)
        alpha = saved(
            [made_from, "alpha"],
            lambda: torn.levels_of(masks(rip.rim)[0]),
            still,
            "gray",
        )

        def rim_of(share: float) -> Path:
            return saved(
                [made_from, rim_colour, share, "rim"],
                lambda: torn.coloured(rip, rim_colour, masks(rip.rim * share)[1]),
                still,
                "bgra",
            )

        rims = tuple(map(rim_of, RIM_AS_IT_SETTLES if rip.rim else ()))
        cast = None
        if shadow:

            def shaded() -> np.ndarray:
                padded = np.pad(masks(rip.rim)[0], margin)
                return torn.black_with(drawing.shadow_of(padded, shadow, size))

            cast = saved(
                [made_from, shadow, margin, "shadow"],
                shaded,
                (box[2] + 2 * margin, tall + 2 * margin),
                "bgra",
            )
        sign = 1 if number % 2 else -1
        return Strip(
            box_left,
            box[2],
            sign * float(distances[number]),
            arrival % 2 == 0,
            alpha,
            rims,
            cast,
        )

    return Strips(
        [strip(arrival, number) for arrival, number in enumerate(order)],
        extended + reach,
        _travel(rip, offset),
        tall,
        margin,
        (round(fall_x), round(fall_y)),
    )
