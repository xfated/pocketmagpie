import math
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie.keys import eased_value
from pocketmagpie.layers import cached_layer
from pocketmagpie.state import UserError
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import Pace

VERSION = 1
LARGE_LONG_EDGE = 4096
# Under 255, so that rounding in the browser's drawing and in ProRes leaves no holes.
SOLID = 250
# A stroke narrower than this in the large drawing is mostly its soft edge, so the zoom
# would show the resampling and not the letter.
FEWEST_SOLID_PIXELS = 8

Size = tuple[int, int]


class Zoom(NamedTuple):
    end_scale: float
    fixed_x: float
    fixed_y: float


def large_size(frame: Size) -> Size:
    enlarged = max(LARGE_LONG_EDGE, *frame) / max(frame)
    width, height = (2 * math.ceil(round(side * enlarged) / 2) for side in frame)
    return width, height


def _alpha(drawing: Path, size: Size) -> np.ndarray:
    raw = run_tool(
        *("ffmpeg", "-i", drawing, "-vf", "alphaextract,format=gray"),
        *("-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo"),
    )
    width, height = size
    return np.frombuffer(raw, np.uint8).reshape(height, width)


def _solid_places(integral: np.ndarray, width: int, height: int) -> np.ndarray:
    sums = integral[height:, width:] - integral[:-height, width:]
    sums -= integral[height:, :-width]
    sums += integral[:-height, :-width]
    return np.argwhere(sums == width * height)


def largest_solid_box(ink: np.ndarray) -> tuple[int, int, int, int] | None:
    rows, columns = ink.shape
    integral = cv2.integral(ink.astype(np.uint8))
    left, top, wide, high = cv2.boundingRect(ink.astype(np.uint8))
    middle = np.array([top + high / 2, left + wide / 2])
    found = None
    narrowest, widest = 1, columns
    while narrowest <= widest:
        width = (narrowest + widest) // 2
        height = math.ceil(width * rows / columns)
        places = _solid_places(integral, width, height)
        if not len(places):
            widest = width - 1
            continue
        off_middle = places + np.array([height, width]) / 2 - middle
        row, column = places[np.square(off_middle).sum(axis=1).argmin()]
        found = int(column), int(row), width, height
        narrowest = width + 1
    if found is None or min(found[2:]) < FEWEST_SOLID_PIXELS:
        return None
    return found


def zoom_into(box: tuple[int, int, int, int], drawing: Size, frame: Size) -> Zoom:
    left, top, width, _ = box
    end_scale = drawing[0] / width
    if end_scale <= 1:
        return Zoom(1, 0, 0)
    reach = end_scale / (end_scale - 1)
    return Zoom(
        end_scale,
        reach * left * frame[0] / drawing[0],
        reach * top * frame[1] / drawing[1],
    )


def opened_share(pace: Pace, number: int, frames: int) -> float:
    along = number / (frames - 1) if frames > 1 else 1.0
    if pace.way == "close":
        along = 1 - along
    shaped = min(1.0, max(0.0, eased_value(pace.ease, along)))
    return pace.from_ + (pace.to - pace.from_) * shaped


def _halved_down_to(drawing: np.ndarray, frame: Size) -> list[np.ndarray]:
    levels = [drawing]
    while levels[-1].shape[1] >= 2 * frame[0]:
        height, width = levels[-1].shape
        half = (width // 2, height // 2)
        levels.append(cv2.resize(levels[-1], half, interpolation=cv2.INTER_AREA))
    return levels


def _seen(
    levels: list[np.ndarray], zoom: Zoom, scale: float, frame: Size
) -> np.ndarray:
    frame_pixels_per_drawn = scale * frame[0] / levels[0].shape[1]
    halvings = max(0, math.floor(-math.log2(frame_pixels_per_drawn)))
    level = levels[min(halvings, len(levels) - 1)]
    across, down = (scale * frame[axis] / level.shape[1 - axis] for axis in range(2))
    # OpenCV counts from the middle of the first pixel, not from its corner.
    placed = np.array(
        [
            [across, 0, zoom.fixed_x * (1 - scale) + (across - 1) / 2],
            [0, down, zoom.fixed_y * (1 - scale) + (down - 1) / 2],
        ]
    )
    shown = cv2.warpAffine(
        level, placed, frame, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    if across <= 1:
        return shown
    return cv2.addWeighted(shown, across, shown, 0, 127.5 * (1 - across))


def _frames(drawing: Path, frame: Size, frames: int, pace: Pace) -> Iterator[bytes]:
    large = large_size(frame)
    alpha = _alpha(drawing, large)
    ink = alpha >= SOLID
    box = largest_solid_box(ink)
    if box is None:
        raise UserError(
            "No letter of these words is solid enough to grow until it covers the "
            "frame. Fix: use a thicker font or a larger size"
        )
    zoom = zoom_into(box, large, frame)
    levels = _halved_down_to(alpha, frame)
    white = np.full(frame[::-1], 255, np.uint8).tobytes()
    for number in range(frames):
        share = opened_share(pace, number, frames)
        if share >= 1:
            yield white
        else:
            yield _seen(levels, zoom, zoom.end_scale**share, frame).tobytes()


def layer(
    drawing: Path, size: Size, fps: float, frames: int, pace: Pace, cache: Path
) -> Path:
    return cached_layer(
        "grown-text",
        [drawing.name, size, fps, frames, pace, VERSION],
        _frames(drawing, size, frames, pace),
        size,
        fps,
        cache,
    )
