import math
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.insets import Ground
from pocketmagpie.layers import cached_layer, layer_path
from pocketmagpie.shadows import BLUR_REACH_IN_SIGMAS
from pocketmagpie.tools import run_tool

VERSION = 1
TALLEST_DRAWN = 720
SOLID_ABOVE = 127
HALF_A_PIXEL = 0.5
BLUR_SHARES = (0.1, 0.4, 0.7, 1.0)

Size = tuple[int, int]
Matte = NDArray[np.uint8]
Plane = NDArray[np.float32]


class Shape(NamedTuple):
    left: int
    top: int
    right: int
    feet: int

    @property
    def height(self) -> int:
        return self.feet - self.top


class Laid(NamedTuple):
    movie: Path
    margins: Size


def layer(
    chain: str,
    ground: Ground,
    sigma: float,
    size: Size,
    room: tuple[float, float],
    frames: int,
    fps: float,
    cache: Path,
) -> Laid:
    reduction = math.ceil(size[1] / TALLEST_DRAWN)
    drawn = max(2, round(size[0] / reduction)), max(2, round(size[1] / reduction))
    settings = ground.model_dump(mode="json")
    made_from = [chain, settings, sigma, size, room, frames, fps, VERSION]
    movie = layer_path(cache, "ground", made_from)
    if not movie.exists():
        mattes = _read(chain, drawn, frames)
        shapes = [_shape(matte) for matte in mattes]
        needed = _margins(shapes, ground, sigma / reduction, drawn)
        across, down = (
            min(margin, math.ceil(past / reduction))
            for margin, past in zip(needed, room, strict=True)
        )
        cached_layer(
            "ground",
            made_from,
            _shadow_frames(mattes, shapes, ground, sigma / reduction, (across, down)),
            (drawn[0] + 2 * across, drawn[1] + 2 * down),
            fps,
            cache,
        )
    across, down = (
        (edge - inner) // 2 * reduction
        for edge, inner in zip(_size(movie), drawn, strict=True)
    )
    return Laid(movie, (across, down))


def _size(movie: Path) -> Size:
    show = ["-select_streams", "v:0", "-show_entries", "stream=width,height"]
    width, height = run_tool("ffprobe", *show, "-of", "csv=p=0", movie).split(b",")
    return int(width), int(height)


def _read(chain: str, size: Size, frames: int) -> Matte:
    width, height = size
    raw = run_tool(
        "ffmpeg",
        *("-filter_complex", f"{chain},scale={width}:{height}:flags=area[matte]"),
        *("-map", "[matte]", "-frames:v", str(frames)),
        *("-pix_fmt", "gray", "-f", "rawvideo"),
        timeout=60 + 2 * frames,
        while_working=True,
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width)


def _shape(matte: Matte) -> Shape | None:
    solid = (matte > SOLID_ABOVE).astype(np.uint8)
    left, top, width, height = cv2.boundingRect(solid)
    return Shape(left, top, left + width, top + height) if width else None


def _margins(
    shapes: list[Shape | None], ground: Ground, sigma: float, size: Size
) -> Size:
    beside = below = 0.0
    for shape in filter(None, shapes):
        across, down = ground.x * shape.height, ground.y * shape.height
        left, right = shape.left + min(across, 0), shape.right + max(across, 0)
        top, bottom = shape.feet + min(down, 0), shape.feet + max(down, 0)
        beside = max(beside, -left, right - size[0])
        below = max(below, -top, bottom - size[1])
    blurred = sigma * BLUR_REACH_IN_SIGMAS
    return math.ceil(beside + blurred) + 1, math.ceil(below + blurred) + 1


def _shadow_frames(
    mattes: Matte,
    shapes: list[Shape | None],
    ground: Ground,
    sigma: float,
    margins: Size,
) -> Iterator[bytes]:
    for matte, shape in zip(mattes, shapes, strict=True):
        if shape:
            yield _lying(matte, shape, ground, sigma, margins).tobytes()
        else:
            yield bytes(math.prod(_canvas(matte, margins)))


def _canvas(matte: Matte, margins: Size) -> Size:
    height, width = matte.shape
    return width + 2 * margins[0], height + 2 * margins[1]


def _lying(
    matte: Matte, shape: Shape, ground: Ground, sigma: float, margins: Size
) -> Matte:
    across, down = margins
    size = _canvas(matte, margins)
    feet = shape.feet - HALF_A_PIXEL
    flattened = np.array(
        [
            [1, -ground.x, across + ground.x * feet],
            [0, -ground.y, down + (1 + ground.y) * feet],
        ]
    )
    cast = cv2.warpAffine(
        _without_steps(matte, ground).astype(np.float32), flattened, size
    )
    far = np.clip(
        (np.arange(size[1]) - down - feet) / (ground.y * shape.height),
        0,
        1,
    ).astype(np.float32)[:, None]
    softened = _softer_further_off(np.asarray(cast, np.float32), far, sigma) * (
        1 - ground.fade * far
    )
    return np.asarray(np.rint(np.clip(softened, 0, 255)), np.uint8)


# warpAffine reads four pixels for each new one, so rows that it would skip are mixed first.
def _without_steps(matte: Matte, ground: Ground) -> Matte:
    rows = round(1 / abs(ground.y))
    return np.asarray(cv2.blur(matte, (1, rows)), np.uint8) if rows > 1 else matte


def _softer_further_off(cast: Plane, far: Plane, sigma: float) -> Plane:
    if not sigma:
        return cast
    softened = np.zeros_like(cast)
    stops = np.array(BLUR_SHARES)
    for number, share in enumerate(BLUR_SHARES):
        weight = np.interp(
            np.maximum(far, stops[0]), stops, np.eye(len(stops))[number]
        ).astype(np.float32)
        softened += cv2.GaussianBlur(cast, (0, 0), sigma * share) * weight
    return softened
