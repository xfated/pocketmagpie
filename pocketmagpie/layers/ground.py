import math
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.insets import Ground
from pocketmagpie.layers import cached_layer, layer_path
from pocketmagpie.tools import run_tool

VERSION = 1
TALLEST_DRAWN = 720
SOLID_ABOVE = 127
BLUR_REACH_IN_SIGMAS = 3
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
    margin: int


def layer(
    chain: str,
    ground: Ground,
    sigma: float,
    size: Size,
    frames: int,
    fps: float,
    cache: Path,
) -> Laid:
    reduction = math.ceil(size[1] / TALLEST_DRAWN)
    drawn = max(2, round(size[0] / reduction)), max(2, round(size[1] / reduction))
    settings = ground.model_dump(mode="json")
    made_from = [chain, settings, sigma, size, frames, fps, VERSION]
    if not layer_path(cache, "ground", made_from).exists():
        mattes = _read(chain, drawn, frames)
        shapes = [_shape(matte) for matte in mattes]
        margin = _margin(shapes, ground, sigma / reduction, drawn)
        cached_layer(
            "ground",
            made_from,
            _laid(mattes, shapes, ground, sigma / reduction, margin),
            (drawn[0] + 2 * margin, drawn[1] + 2 * margin),
            fps,
            cache,
        )
    movie = layer_path(cache, "ground", made_from)
    return Laid(movie, (_width(movie) - drawn[0]) // 2 * reduction)


def _width(movie: Path) -> int:
    show = ["-select_streams", "v:0", "-show_entries", "stream=width"]
    return int(run_tool("ffprobe", *show, "-of", "csv=p=0", movie))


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


def _margin(
    shapes: list[Shape | None], ground: Ground, sigma: float, size: Size
) -> int:
    past = 0.0
    for shape in filter(None, shapes):
        across, down = ground.x * shape.height, ground.y * shape.height
        past = max(
            past,
            -(shape.left + min(across, 0)),
            shape.right + max(across, 0) - size[0],
            -(shape.feet + min(down, 0)),
            shape.feet + max(down, 0) - size[1],
        )
    return math.ceil(past + sigma * BLUR_REACH_IN_SIGMAS) + 1


def _laid(
    mattes: Matte,
    shapes: list[Shape | None],
    ground: Ground,
    sigma: float,
    margin: int,
) -> Iterator[bytes]:
    for matte, shape in zip(mattes, shapes, strict=True):
        if shape:
            yield _lying(matte, shape, ground, sigma, margin).tobytes()
        else:
            yield bytes(math.prod(edge + 2 * margin for edge in matte.shape))


def _lying(
    matte: Matte, shape: Shape, ground: Ground, sigma: float, margin: int
) -> Matte:
    height, width = (edge + 2 * margin for edge in matte.shape)
    flattened = np.array(
        [
            [1, -ground.x, margin + ground.x * shape.feet],
            [0, -ground.y, margin + (1 + ground.y) * shape.feet],
        ]
    )
    cast = cv2.warpAffine(
        _without_steps(matte, ground).astype(np.float32), flattened, (width, height)
    )
    far = np.clip(
        (np.arange(height) + 0.5 - margin - shape.feet) / (ground.y * shape.height),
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
