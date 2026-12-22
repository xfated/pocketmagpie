import math
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import cached_gray_layer, line_width, unit

VERSION = 1
DEPTH_LEVELS = 5
DROPS_PER_SQUARE_HEIGHT = 550
NEARNESS_BIAS = 1.5
THICKNESS_PER_HEIGHT = 0.0018
LEAST_BRIGHTNESS = 0.3
SUBPIXEL_BITS = 4
SMALLEST_BLUR_PIXELS = 0.3
FIRST_SALT, PHASE_SALT, COLUMN_SALT = 1, 2, 3


class Look(NamedTuple):
    angle: float
    speed: float
    length: float
    blur: float
    seed: int


class Moment(NamedTuple):
    density: float
    opacity: float


class Drops(NamedTuple):
    head: np.ndarray
    tail: np.ndarray
    depth: np.ndarray


def _reach(look: Look, size: tuple[int, int]) -> tuple[float, float]:
    width, height = size
    turn = math.radians(look.angle)
    along = (width * abs(math.sin(turn)) + height * abs(math.cos(turn))) / 2
    across = (width * abs(math.cos(turn)) + height * abs(math.sin(turn))) / 2
    return along, across


def most_drops(look: Look, size: tuple[int, int]) -> int:
    along, across = _reach(look, size)
    height = size[1]
    travel = 2 * along + look.length * height
    return math.ceil(DROPS_PER_SQUARE_HEIGHT * 2 * across * travel / height**2)


def drops(
    look: Look, count: int, frame: int, size: tuple[int, int], fps: float
) -> Drops:
    width, height = size
    turn = math.radians(look.angle)
    way = np.array([math.sin(turn), math.cos(turn)])
    side = np.array([math.cos(turn), -math.sin(turn)])
    along_reach, across_reach = _reach(look, size)
    drop = np.arange(count, dtype=np.uint64)
    never = np.zeros(count, np.uint64)
    depth = unit(look.seed, drop, never, FIRST_SALT) ** NEARNESS_BIAS
    length = look.length * height * (0.35 + 1.3 * depth)
    speed = look.speed * height * (0.5 + depth)
    travel = 2 * along_reach + length
    phase = frame / fps * speed / travel + unit(look.seed, drop, never, PHASE_SALT)
    cycle = np.floor(phase)
    along = -along_reach + (phase - cycle) * travel
    column = unit(look.seed, drop, cycle.astype(np.uint64), COLUMN_SALT)
    across = (2 * column - 1) * across_reach
    centre = np.array([width / 2, height / 2])
    head = centre + along[:, None] * way + across[:, None] * side
    tail = head - length[:, None] * way
    return Drops(head, tail, depth)


def alpha(
    look: Look, moment: Moment, frame: int, size: tuple[int, int], fps: float
) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    count = math.ceil(moment.density * most_drops(look, size))
    if count == 0 or moment.opacity <= 0:
        return drawn
    found = drops(look, count, frame, size, fps)
    level = np.minimum(DEPTH_LEVELS - 1, (found.depth * DEPTH_LEVELS).astype(int))
    scale = 1 << SUBPIXEL_BITS
    for each in range(DEPTH_LEVELS):
        picked = level == each
        if not picked.any():
            continue
        nearness = (each + 0.5) / DEPTH_LEVELS
        thickness, thinness = line_width(
            THICKNESS_PER_HEIGHT * (0.4 + 1.6 * nearness), height
        )
        brightness = (
            255
            * thinness
            * moment.opacity
            * (LEAST_BRIGHTNESS + (1 - LEAST_BRIGHTNESS) * nearness)
        )
        lines = np.stack([found.tail[picked], found.head[picked]], axis=1)
        points = np.rint(lines * scale).astype(np.int32)
        cv2.polylines(
            drawn,
            list(points),
            False,
            round(brightness),
            thickness,
            cv2.LINE_AA,
            SUBPIXEL_BITS,
        )
    sigma = look.blur * height
    if sigma >= SMALLEST_BLUR_PIXELS:
        blurred: np.ndarray = cv2.GaussianBlur(drawn, (0, 0), sigma)
        return blurred
    return drawn


def _frames(
    look: Look,
    moments: list[Moment],
    first_frame: int,
    size: tuple[int, int],
    fps: float,
) -> Iterator[bytes]:
    for number, moment in enumerate(moments):
        yield alpha(look, moment, first_frame + number, size, fps).tobytes()


def layer(
    look: Look,
    moments: list[Moment],
    first_frame: int,
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    return cached_gray_layer(
        "rain",
        [look, moments, first_frame, size, fps, VERSION],
        _frames(look, moments, first_frame, size, fps),
        size,
        fps,
        cache,
    )
