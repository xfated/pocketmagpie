import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from contextvars import ContextVar
from functools import cache
from pathlib import Path
from threading import Lock
from typing import Any

import cv2
import numpy as np

from pocketmagpie.machine_budget import SharedTurn
from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_frames


def layer_path(cache: Path, name: str, made_from: object) -> Path:
    return cache / f"{name}-{short_fingerprint(made_from, 24)}.mkv"


def smooth(low: float, high: float, at: Any) -> Any:
    along = np.clip((at - low) / (high - low), 0, 1)
    return along * along * (3 - 2 * along)


_being_made: defaultdict[str, Lock] = defaultdict(Lock)


class NotMadeYet(Exception):
    pass


_only_what_is_made: ContextVar[bool] = ContextVar("only_what_is_made", default=False)


@contextmanager
def only_what_is_made() -> Iterator[None]:
    token = _only_what_is_made.set(True)
    try:
        yield
    finally:
        _only_what_is_made.reset(token)


@contextmanager
def made_by_one_thread(output: Path) -> Iterator[bool]:
    if _only_what_is_made.get():
        if not output.exists():
            raise NotMadeYet(output.name)
        yield True
        return
    with _being_made[str(output)]:
        yield output.exists()


def cached_layer(
    name: str,
    made_from: object,
    frames: Iterable[bytes],
    size: tuple[int, int],
    fps: float,
    cache: Path,
    pixels: str = "gray",
) -> Path:
    output = layer_path(cache, name, made_from)
    with made_by_one_thread(output) as is_made:
        if not is_made:
            refuse_links(output)
            cache.mkdir(parents=True, exist_ok=True)
            encode_frames(frames, size, fps, output, pixels)
    return output


def cached_still(
    name: str,
    made_from: object,
    version: int,
    draw: Callable[[], np.ndarray],
    size: tuple[int, int],
    fps: float,
    cache: Path,
    pixels: str,
) -> Path:
    return cached_layer(
        name,
        [made_from, size, fps, version],
        (draw().tobytes() for _ in range(1)),
        size,
        fps,
        cache,
        pixels,
    )


# OpenCV's threads wait for each other in a busy loop. On thousands of small pictures that
# doubled the processor time of an oil painting on 4 processors.
def one_opencv_thread() -> AbstractContextManager[None]:
    return _painting_with_one_thread.shared(_opencv_on_one_thread())


_painting_with_one_thread = SharedTurn()


@contextmanager
def _opencv_on_one_thread() -> Iterator[None]:
    before = cv2.getNumThreads()
    cv2.setNumThreads(1)
    try:
        yield
    finally:
        cv2.setNumThreads(before)


def even_up(length: float) -> int:
    return 2 * math.ceil(length / 2)


HASH_SEEDS = [0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9]
HASH_STEPS = [(30, 0xBF58476D1CE4E5B9), (27, 0x94D049BB133111EB)]


def unit(seed: int, first: np.ndarray, second: np.ndarray, salt: int) -> np.ndarray:
    parts = [np.uint64(seed % 2**64), first, second]
    with np.errstate(over="ignore"):
        state = np.full(first.shape, np.uint64(salt) * np.uint64(HASH_SEEDS[0]))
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
    """OpenCV's thick anti-aliased lines are wider than their thickness and jump, so their widths are measured."""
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


def box_around(mask: np.ndarray) -> tuple[slice, slice]:
    left, top, width, height = cv2.boundingRect(mask.view(np.uint8))
    return slice(top, top + height), slice(left, left + width)


def drawn_once_while_held[P](
    poses: Iterable[P], draw: Callable[[P], np.ndarray]
) -> Iterator[bytes]:
    before: tuple[P, bytes] | None = None
    for pose in poses:
        if before is None or before[0] != pose:
            before = (pose, draw(pose).tobytes())
        yield before[1]


def paint_over(
    image: np.ndarray, cover: np.ndarray, colour: tuple[int, int, int], opacity: float
) -> None:
    left, top, width, height = cv2.boundingRect(cover)
    if not width or opacity <= 0:
        return
    part = image[top : top + height, left : left + width]
    cover = cover[top : top + height, left : left + width]
    rows, columns = np.nonzero(cover)
    under = part[rows, columns].astype(np.float32)
    over = cover[rows, columns].astype(np.float32)[:, None] * (opacity / 255)
    kept = under[:, 3:] / 255 * (1 - over)
    alpha = over + kept
    mixed = (np.array(colour, np.float32) * over + under[:, :3] * kept) / np.maximum(
        alpha, 1e-9
    )
    part[rows, columns] = np.rint(np.hstack([mixed, alpha * 255])).astype(np.uint8)
