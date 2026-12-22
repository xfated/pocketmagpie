import math
from collections.abc import Callable, Iterable, Iterator, Sequence
from functools import cache
from pathlib import Path

import cv2
import numpy as np

from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_gray_frames


def cached_gray_layer(
    name: str,
    made_from: object,
    frames: Iterable[bytes],
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    output = cache / f"{name}-{short_fingerprint(made_from, 24)}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    cache.mkdir(parents=True, exist_ok=True)
    encode_gray_frames(frames, size, fps, output)
    return output


HASH_SEEDS = [0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9]
HASH_STEPS = [(30, 0xBF58476D1CE4E5B9), (27, 0x94D049BB133111EB)]


def unit(
    seed: int, first: np.ndarray, second: np.ndarray, salt: int | np.ndarray
) -> np.ndarray:
    parts = [np.uint64(seed % 2**64), first, second]
    with np.errstate(over="ignore"):
        state = np.asarray(salt, np.uint64) * np.uint64(HASH_SEEDS[0]) + np.zeros(
            np.broadcast(first, salt).shape, np.uint64
        )
        for part, step in zip(parts, HASH_SEEDS, strict=True):
            state = state + np.asarray(part, np.uint64) * np.uint64(step)
        for shift, factor in HASH_STEPS:
            state = (state ^ (state >> np.uint64(shift))) * np.uint64(factor)
        state = state ^ (state >> np.uint64(31))
    return np.asarray(state >> np.uint64(11), float) / 2.0**53


WIDEST_LINE = 48
CALIBRATION_LENGTH = 100
SUBPIXEL_BITS = 4


@cache
def _ink_widths() -> list[float]:
    widths = []
    for thickness in range(1, WIDEST_LINE + 1):
        drawn = np.zeros((CALIBRATION_LENGTH + 2, 4 * WIDEST_LINE), np.uint8)
        top, bottom = (
            np.array([[2 * WIDEST_LINE, y]]) * (1 << SUBPIXEL_BITS)
            for y in (1, 1 + CALIBRATION_LENGTH)
        )
        cv2.polylines(
            drawn,
            [np.concatenate([top, bottom]).astype(np.int32)],
            False,
            255,
            thickness,
            cv2.LINE_AA,
            SUBPIXEL_BITS,
        )
        widths.append(float(drawn.sum()) / 255 / CALIBRATION_LENGTH)
    return widths


def line_width(share: float, height: int) -> tuple[int, float]:
    """The thickness to draw and the share of full grey to draw it in, so that the ink is share * height pixels wide. OpenCV's thick anti-aliased lines are wider than their thickness and jump, so the widths are measured."""
    wanted = share * height
    widths = _ink_widths()
    thickness = next((n for n, w in enumerate(widths, 1) if w >= wanted), WIDEST_LINE)
    return thickness, min(1.0, wanted / widths[thickness - 1])


def reached(
    low: Sequence[float], high: Sequence[float], size: tuple[int, int]
) -> tuple[slice, slice]:
    left, top = (max(0, math.floor(edge)) for edge in low)
    right, bottom = (
        min(side, math.ceil(edge)) for side, edge in zip(size, high, strict=True)
    )
    return slice(top, max(top, bottom)), slice(left, max(left, right))


def drawn_once_while_held[P](
    poses: Sequence[P], draw: Callable[[P], np.ndarray]
) -> Iterator[bytes]:
    before: tuple[P, bytes] | None = None
    for pose in poses:
        if before is None or before[0] != pose:
            before = (pose, draw(pose).tobytes())
        yield before[1]
