import math
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import SUBPIXEL_BITS, cached_gray_layer, unit

VERSION = 5
SPECKS_PER_SQUARE_HEIGHT = 60
HAIRS_PER_SQUARE_HEIGHT = 6
SPECK_RADIUS = (0.0013, 0.0065)
SPECK_SIZE_SKEW = 4
BUSY_SKEW = 2
BLOTCH_CHANCE = 0.05
BLOTCH_RADIUS = (0.008, 0.018)
BLOTCH_LIGHTNESS = 0.7
LUMP_PLACE_PARTS = 4
LUMP_SHAPE_PARTS = 8
LUMP_LONGER = (1.2, 2.5)
LUMP_BUMPS = 3
LUMP_FADE = 1.3
LUMP_BUMPINESS = 0.5
EDGE_SOFTNESS = 0.0019
HAIR_PARTS = 10
HAIR_LENGTH = (0.015, 0.05)
HAIR_BEND = 1.0
HAIR_CURL = 4.0
HAIR_WOBBLE = 0.8
HAIR_WIDTH = 0.0018
HAIR_BLUR = 0.25
HAIR_END_SHARE = 0.3
HAIR_UNEVEN = 0.3
HAIR_STEP_PIXELS = 2.0
HAIR_SAMPLING = 4
MARK_STRENGTH = (0.25, 0.8)
STRENGTH_SKEW = 2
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

type Alpha = Callable[[int, float, int, tuple[int, int], float], np.ndarray]


def _between(low_high: tuple[float, float], share: float) -> float:
    low, high = low_high
    return low + (high - low) * share


def _marks(
    seed: int, count: int, frame: int, salt: int, parts: int = DRAWN_PARTS
) -> np.ndarray:
    mark = np.arange(count, dtype=np.uint64)
    now = np.full(count, frame, np.uint64)
    return np.stack([unit(seed, mark, now, salt * 16 + n) for n in range(parts)], 1)


def _fixed(points: np.ndarray) -> np.ndarray:
    return np.rint(points * (1 << SUBPIXEL_BITS)).astype(np.int32)


def _lay_on(drawn: np.ndarray, patch: np.ndarray, left: int, top: int) -> None:
    height, width = drawn.shape
    x0, y0 = max(0, left), max(0, top)
    x1, y1 = min(width, left + patch.shape[1]), min(height, top + patch.shape[0])
    if x0 < x1 and y0 < y1:
        covered = drawn[y0:y1, x0:x1]
        np.maximum(
            covered, patch[y0 - top : y1 - top, x0 - left : x1 - left], out=covered
        )


def _grey(strength: float) -> float:
    return 255 * _between(MARK_STRENGTH, strength**STRENGTH_SKEW)


def _draw_lump(
    drawn: np.ndarray,
    centre: tuple[float, float],
    radius: float,
    shape: np.ndarray,
    grey: float,
) -> None:
    height = drawn.shape[0]
    edge = max(EDGE_SOFTNESS * height, LUMP_FADE * radius)
    longer = math.sqrt(_between(LUMP_LONGER, shape[0]))
    turn = shape[1] * math.pi
    folds = np.arange(2, 2 + LUMP_BUMPS)
    bumps = (
        LUMP_BUMPINESS
        * (shape[2:5] * 2 - 1)
        / folds
        * np.exp(1j * shape[5:8] * 2 * math.pi)
    )
    reach = radius * longer * (1 + np.abs(bumps).sum()) + edge
    x0, y0 = math.floor(centre[0] - reach), math.floor(centre[1] - reach)
    x1, y1 = math.ceil(centre[0] + reach) + 1, math.ceil(centre[1] + reach) + 1
    across = (np.arange(x0, x1, dtype=np.float32) + (0.5 - centre[0]))[None, :]
    down = (np.arange(y0, y1, dtype=np.float32) + (0.5 - centre[1]))[:, None]
    turned = (across + 1j * down) * np.exp(-1j * turn)
    u, v = turned.real / longer, turned.imag * longer
    distance = np.hypot(u, v)
    direction = (u + 1j * v) / np.maximum(distance, 1e-9)
    outline = radius * (1 + sum((b * direction**k).real for b, k in zip(bumps, folds)))
    ramp = np.clip((outline - distance) / edge + 0.5, 0, 1)
    ramp *= ramp * (3 - 2 * ramp)
    _lay_on(drawn, np.rint(grey * ramp).astype(np.uint8), x0, y0)


def _draw_speck(drawn: np.ndarray, mark: np.ndarray) -> None:
    height, width = drawn.shape
    radius = _between(SPECK_RADIUS, mark[2] ** SPECK_SIZE_SKEW) * height
    _draw_lump(
        drawn,
        (mark[0] * width, mark[1] * height),
        radius,
        mark[LUMP_PLACE_PARTS:],
        _grey(mark[3]),
    )


def _draw_blotch(drawn: np.ndarray, seed: int, frame: int) -> None:
    height, width = drawn.shape
    x, y, size, strength = _marks(seed, 1, frame, BLOTCH_SALT)[0, :4]
    shape = _marks(seed, 1, frame, BLOTCH_SHAPE_SALT, LUMP_SHAPE_PARTS)[0]
    radius = _between(BLOTCH_RADIUS, size) * height
    grey = BLOTCH_LIGHTNESS * _grey(strength)
    _draw_lump(drawn, (x * width, y * height), radius, shape, grey)


def _hair_outline(mark: np.ndarray, height: int) -> tuple[np.ndarray, np.ndarray]:
    turn, long, bend, _, curl, wobble, wobble_phase, width_phase = mark[2:10]
    length = _between(HAIR_LENGTH, long) * height
    steps = math.ceil(length / HAIR_STEP_PIXELS)
    along = (np.arange(steps) + 0.5) / steps
    sweep = (bend * 2 - 1) * HAIR_BEND * (1 + HAIR_CURL * curl**6)
    heading = (
        turn * 2 * math.pi
        + sweep * (along - 0.5)
        + HAIR_WOBBLE
        * (wobble - 0.5)
        * np.sin(2 * math.pi * (1.5 * along + wobble_phase))
    )
    way = np.stack([np.cos(heading), np.sin(heading)], 1) * (length / steps)
    points = np.vstack([[0.0, 0.0], np.cumsum(way, 0)])
    ends = np.linspace(0, 1, steps + 1)
    thin = HAIR_END_SHARE + (1 - HAIR_END_SHARE) * np.sin(math.pi * ends) ** 0.5
    uneven = 1 + HAIR_UNEVEN * np.sin(2 * math.pi * (2 * ends + width_phase))
    return points, HAIR_WIDTH * height * thin * uneven


def _draw_hair(drawn: np.ndarray, mark: np.ndarray) -> None:
    height, width = drawn.shape
    points, widths = _hair_outline(mark, height)
    points += [mark[0] * width, mark[1] * height]
    edge = EDGE_SOFTNESS * height
    pad = math.ceil(widths.max() + 3 * edge)
    left, top = (math.floor(v) - pad for v in points.min(0))
    right, bottom = (math.ceil(v) + pad for v in points.max(0))
    big = np.zeros(
        ((bottom - top) * HAIR_SAMPLING, (right - left) * HAIR_SAMPLING), np.uint8
    )
    spots = _fixed((points - [left, top]) * HAIR_SAMPLING)
    for before, after, wide in zip(spots[:-1], spots[1:], widths[:-1] * HAIR_SAMPLING):
        covered = 2 * math.ceil((wide - 1) / 2) + 1
        shade = round(255 * min(1.0, wide / covered))
        thick = max(1, covered - 1)
        cv2.line(
            big, tuple(before), tuple(after), shade, thick, cv2.LINE_8, SUBPIXEL_BITS
        )
    small = cv2.resize(
        big.astype(np.float32),
        (right - left, bottom - top),
        interpolation=cv2.INTER_AREA,
    )
    soft = cv2.GaussianBlur(small, (0, 0), edge * HAIR_BLUR)
    _lay_on(drawn, np.rint(soft * (_grey(mark[5]) / 255)).astype(np.uint8), left, top)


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
    for mark in _marks(
        seed, specks, frame, SPECK_SALT, LUMP_PLACE_PARTS + LUMP_SHAPE_PARTS
    ):
        _draw_speck(drawn, mark)
    for mark in _marks(seed, hairs, frame, HAIR_SALT, HAIR_PARTS):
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
