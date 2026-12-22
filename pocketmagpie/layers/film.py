import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import SUBPIXEL_BITS, cached_gray_layer, line_width, unit

VERSION = 2
SPECKS_PER_SQUARE_HEIGHT = 60
HAIRS_PER_SQUARE_HEIGHT = 6
SPECK_RADIUS = (0.001, 0.005)
SPECK_SIZE_SKEW = 4
BUSY_SKEW = 2
BLOTCH_CHANCE = 0.05
BLOTCH_RADIUS = (0.006, 0.014)
BLOTCH_CORNERS = 7
HAIR_LENGTH = (0.015, 0.05)
HAIR_BEND = 0.6
LINE_WIDTH = 0.0018
MARK_STRENGTH = (0.45, 0.95)
DRAWN_PARTS = 7
SPECK_SALT, HAIR_SALT, BLOTCH_SALT, BLOTCH_SHAPE_SALT = 1, 2, 3, 4
BUSY_SALT, SPECK_ROUND_SALT, HAIR_ROUND_SALT, BLOTCH_ROLL_SALT = 80, 81, 82, 83
LIFE_SALT, SHIFT_SALT, JITTER_SALT, PATCH_SALT, PLACE_SALT = 100, 101, 102, 103, 110
SCRATCH_SLOTS = 5
SCRATCH_LIFE_SECONDS = (0.5, 4.0)
SCRATCH_WIDTH = (0.0008, 0.002)
SCRATCH_WANDER = 0.004
SCRATCH_WANDER_PERIOD_SECONDS = 3.0
SCRATCH_JITTER = 0.001
SCRATCH_STRENGTH = (0.3, 1.0)
SCRATCH_STRENGTH_SKEW = 3
SCRATCH_PATCH = 0.12
PATCH_KNOTS = math.ceil(1 / SCRATCH_PATCH) + 1
SCRATCH_PATCH_SECONDS = 0.15
SCRATCH_LEAST_SHARE = 0.05
SCRATCH_ODDS = (0.25, 0.95)
TRAMLINE_CHANCE = 0.25
TRAMLINE_GAP = (0.004, 0.01)
SECONDS_NOISE = 1e-9
CIRCLE_EDGE_PIXELS = (
    0.3  # OpenCV anti-aliased circles reach about 0.3 px past their radius
)

type Alpha = Callable[[int, float, int, tuple[int, int], float], np.ndarray]


def _between(low_high: tuple[float, float], share: float) -> float:
    low, high = low_high
    return low + (high - low) * share


def _marks(seed: int, count: int, frame: int, salt: int) -> np.ndarray:
    mark = np.arange(count, dtype=np.uint64)
    now = np.full(count, frame, np.uint64)
    return np.stack(
        [unit(seed, mark, now, salt * 16 + n) for n in range(DRAWN_PARTS)], 1
    )


def _fixed(points: np.ndarray) -> np.ndarray:
    return np.rint(points * (1 << SUBPIXEL_BITS)).astype(np.int32)


def _grey(share: float, thinness: float) -> int:
    return round(255 * thinness * _between(MARK_STRENGTH, share))


def _draw_speck(drawn: np.ndarray, mark: np.ndarray) -> None:
    height, width = drawn.shape
    x, y, radius, strength = mark[:4]
    wanted = _between(SPECK_RADIUS, radius**SPECK_SIZE_SKEW) * height
    pixels = max(0.0, wanted - CIRCLE_EDGE_PIXELS)
    reach = pixels + 2 * CIRCLE_EDGE_PIXELS
    cv2.circle(
        drawn,
        tuple(_fixed(np.array([x * width, y * height]))),
        round(pixels * (1 << SUBPIXEL_BITS)),
        _grey(strength, min(1, wanted / reach) ** 2),
        -1,
        cv2.LINE_AA,
        SUBPIXEL_BITS,
    )


def _draw_blotch(drawn: np.ndarray, seed: int, frame: int) -> None:
    height, width = drawn.shape
    x, y, size, strength = _marks(seed, 1, frame, BLOTCH_SALT)[0, :4]
    corners = _marks(seed, 1, frame, BLOTCH_SHAPE_SALT)[0]
    reach = _between(BLOTCH_RADIUS, size) * height
    turns = 2 * math.pi * (np.arange(BLOTCH_CORNERS) + corners / 2) / BLOTCH_CORNERS
    radii = reach * (0.5 + 0.5 * corners)
    points = np.stack([np.cos(turns), np.sin(turns)], 1) * radii[:, None]
    points += [x * width, y * height]
    cv2.fillPoly(
        drawn, [_fixed(points)], _grey(strength, 1), cv2.LINE_AA, SUBPIXEL_BITS
    )


def _draw_hair(drawn: np.ndarray, mark: np.ndarray) -> None:
    height, width = drawn.shape
    x, y, turn, long, bend, strength = mark[:6]
    reach = _between(HAIR_LENGTH, long) * height
    way = np.array([math.cos(turn * 2 * math.pi), math.sin(turn * 2 * math.pi)])
    start = np.array([x * width, y * height])
    side = (bend - 0.5) * HAIR_BEND * reach * way[::-1] * np.array([-1, 1])
    points = np.array([start, start + way * reach / 2 + side, start + way * reach])
    pixels, thinness = line_width(LINE_WIDTH, height)
    cv2.polylines(
        drawn,
        [_fixed(points)],
        False,
        _grey(strength, thinness),
        pixels,
        cv2.LINE_AA,
        SUBPIXEL_BITS,
    )


def _whole(count: float, seed: int, frame: int, salt: int) -> int:
    return math.floor(count + _frame_number(seed, frame, salt))


def dust_alpha(
    seed: int, amount: float, frame: int, size: tuple[int, int], fps: float
) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    area = width / height
    busy = BUSY_SKEW * _frame_number(seed, frame, BUSY_SALT) ** 2
    specks = _whole(
        amount * SPECKS_PER_SQUARE_HEIGHT * area * busy, seed, frame, SPECK_ROUND_SALT
    )
    hairs = _whole(
        amount * HAIRS_PER_SQUARE_HEIGHT * area * busy, seed, frame, HAIR_ROUND_SALT
    )
    for mark in _marks(seed, specks, frame, SPECK_SALT):
        _draw_speck(drawn, mark)
    for mark in _marks(seed, hairs, frame, HAIR_SALT):
        _draw_hair(drawn, mark)
    if _frame_number(seed, frame, BLOTCH_ROLL_SALT) < BLOTCH_CHANCE * amount:
        _draw_blotch(drawn, seed, frame)
    return drawn


def _slot_number(seed: int, slot: int, salt: int, frame: int = 0) -> float:
    return float(
        unit(seed, np.array([slot], np.uint64), np.array([frame], np.uint64), salt)[0]
    )


def _frame_number(seed: int, frame: int, salt: int) -> float:
    return _slot_number(seed, 0, salt, frame)


class Scratch(NamedTuple):
    x: float
    width: float
    strength: float
    patches: np.ndarray
    tramline: float | None


def _knot_row(seed: int, slot: int, stamp: int) -> np.ndarray:
    knots = np.arange(PATCH_KNOTS, dtype=np.uint64) + np.uint64(slot * 1000)
    return unit(seed, knots, np.full(PATCH_KNOTS, stamp, np.uint64), PATCH_SALT)


def _patches(seed: int, slot: int, stretch: int, seconds: float) -> np.ndarray:
    step, along = divmod(seconds / SCRATCH_PATCH_SECONDS, 1)
    stamp = stretch * 100000 + int(step)
    before, after = (_knot_row(seed, slot, stamp + moment) for moment in (0, 1))
    return np.asarray(before + (after - before) * along, dtype=float)


def scratch_at(seed: int, slot: int, seconds: float, amount: float) -> Scratch | None:
    life = _between(SCRATCH_LIFE_SECONDS, _slot_number(seed, slot, LIFE_SALT))
    shift = _slot_number(seed, slot, SHIFT_SALT) * life
    stretch, age = divmod(seconds + shift + SECONDS_NOISE, life)
    place = [
        _slot_number(seed, slot, PLACE_SALT + n, int(stretch))
        for n in range(DRAWN_PARTS)
    ]
    if place[0] > _between(SCRATCH_ODDS, amount):
        return None
    phase = place[2] * 2 * math.pi
    wander = SCRATCH_WANDER * math.sin(
        2 * math.pi * age / SCRATCH_WANDER_PERIOD_SECONDS + phase
    )
    tramline = _between(TRAMLINE_GAP, place[5]) if place[4] < TRAMLINE_CHANCE else None
    return Scratch(
        0.03 + 0.94 * place[1] + wander,
        _between(SCRATCH_WIDTH, place[3]),
        _between(SCRATCH_STRENGTH, place[6] ** SCRATCH_STRENGTH_SKEW),
        _patches(seed, slot, int(stretch), age),
        tramline if slot == 0 else None,
    )


def _draw_line(
    drawn: np.ndarray, x: float, wide: float, strength: float, patches: np.ndarray
) -> None:
    height, width = drawn.shape
    rows = np.interp(
        np.linspace(0, PATCH_KNOTS - 1, height), np.arange(PATCH_KNOTS), patches
    )
    along = SCRATCH_LEAST_SHARE + (1 - SCRATCH_LEAST_SHARE) * rows**2
    first = max(0, math.floor(x - wide / 2))
    last = min(width, math.ceil(x + wide / 2) + 1)
    columns = np.arange(first, last)
    cover = np.clip(
        np.minimum(columns + 1, x + wide / 2) - np.maximum(columns, x - wide / 2), 0, 1
    )
    ink = np.ceil(255 * strength * along[:, None] * cover[None, :]).astype(np.uint8)
    drawn[:, first:last] = np.maximum(drawn[:, first:last], ink)


def scratch_alpha(
    seed: int, amount: float, frame: int, size: tuple[int, int], fps: float
) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    for slot in range(math.ceil(round(amount * SCRATCH_SLOTS, 3))):
        found = scratch_at(seed, slot, frame / fps, amount)
        if found:
            jitter = (_slot_number(seed, slot, JITTER_SALT, frame) - 0.5) * 2
            x = (found.x + jitter * SCRATCH_JITTER) * width
            wide = found.width * height
            _draw_line(drawn, x, wide, found.strength, found.patches)
            if found.tramline:
                gap = found.tramline * height
                _draw_line(
                    drawn, x + gap, wide, found.strength * 0.8, found.patches[::-1]
                )
    return drawn


def _frames(
    draw: Alpha,
    seed: int,
    amounts: list[float],
    first_frame: int,
    size: tuple[int, int],
    fps: float,
) -> Iterator[bytes]:
    for number, amount in enumerate(amounts):
        yield draw(seed, amount, first_frame + number, size, fps).tobytes()


def layer(
    name: str,
    draw: Alpha,
    seed: int,
    amounts: list[float],
    first_frame: int,
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    return cached_gray_layer(
        name,
        [seed, amounts, first_frame, size, fps, VERSION],
        _frames(draw, seed, amounts, first_frame, size, fps),
        size,
        fps,
        cache,
    )
