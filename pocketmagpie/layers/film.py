import math
from collections.abc import Callable, Iterator
from pathlib import Path

import cv2
import numpy as np

from pocketmagpie.layers import SUBPIXEL_BITS, cached_gray_layer, line_width, unit

VERSION = 1
SPECKS_PER_SQUARE_HEIGHT = 100
HAIRS_PER_SQUARE_HEIGHT = 10
SCRATCHES = 8
SPECK_RADIUS = (0.001, 0.005)
HAIR_LENGTH = (0.015, 0.05)
HAIR_BEND = 0.6
SCRATCH_LIFE_SECONDS = (0.15, 0.7)
SCRATCH_LEAN = 0.04
SCRATCH_DRIFT_PER_SECOND = 0.012
LINE_WIDTH = 0.0018
SCRATCH_SHARE_THAT_SHOW = 0.75
MARK_STRENGTH = (0.45, 0.95)
SPECK_SALT, HAIR_SALT, LIFE_SALT, PLACE_SALT = 1, 2, 3, 4
DRAWN_PARTS = 7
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
    wanted = _between(SPECK_RADIUS, radius**2) * height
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


def dust_alpha(
    seed: int, amount: float, frame: int, size: tuple[int, int], fps: float
) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    area = width / height
    specks = math.ceil(amount * SPECKS_PER_SQUARE_HEIGHT * area)
    hairs = math.ceil(amount * HAIRS_PER_SQUARE_HEIGHT * area)
    for mark in _marks(seed, specks, frame, SPECK_SALT):
        _draw_speck(drawn, mark)
    for mark in _marks(seed, hairs, frame, HAIR_SALT):
        _draw_hair(drawn, mark)
    return drawn


def _slot_number(seed: int, slot: int, salt: int, frame: int = 0) -> float:
    return float(
        unit(seed, np.array([slot], np.uint64), np.array([frame], np.uint64), salt)[0]
    )


def _scratch_ends(
    seed: int, slot: int, frame: int, size: tuple[int, int], fps: float
) -> tuple[np.ndarray, float] | None:
    width, height = size
    life = _between(SCRATCH_LIFE_SECONDS, _slot_number(seed, slot, LIFE_SALT))
    shift = _slot_number(seed, slot, LIFE_SALT + 1) * life
    stretch, age = divmod(frame / fps + shift + SECONDS_NOISE, life)
    stretch = int(stretch)
    place = [
        _slot_number(seed, slot, PLACE_SALT * 16 + n, stretch)
        for n in range(DRAWN_PARTS)
    ]
    if place[0] > SCRATCH_SHARE_THAT_SHOW:
        return None
    x = (
        place[1] * width
        + (place[2] - 0.5) * 2 * SCRATCH_DRIFT_PER_SECOND * height * age
    )
    lean = (place[3] - 0.5) * 2 * SCRATCH_LEAN * height
    top = place[4] * height / 2
    bottom = top + (0.3 + 0.7 * place[5]) * (height - top)
    return np.array([[x - lean / 2, top], [x + lean / 2, bottom]]), place[6]


def scratch_alpha(
    seed: int, amount: float, frame: int, size: tuple[int, int], fps: float
) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    pixels, thinness = line_width(LINE_WIDTH, height)
    for slot in range(math.ceil(amount * SCRATCHES)):
        found = _scratch_ends(seed, slot, frame, size, fps)
        if found:
            ends, strength = found
            cv2.polylines(
                drawn,
                [_fixed(ends)],
                False,
                _grey(strength, thinness),
                pixels,
                cv2.LINE_AA,
                SUBPIXEL_BITS,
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
