import math
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, reached
from pocketmagpie.tools import decode_rgba_frames

VERSION = 1
# ffmpeg's remap takes the nearest pixel, so it reads from the shot scaled up this much.
SHOT_SCALE = 2
# Low, so that half-faded letters keep their shape.
LEAST_LETTER_ALPHA = 16
# Shares of the font size, taken from the look of a prototype on 1080x1920 frames.
SMOOTHING_SHARE = 0.008
RIM_SHARE = 0.008
LIGHT_ACROSS, LIGHT_TOWARDS = 0.78, 0.62


class Shape(NamedTuple):
    size_px: float
    edge_px: float
    bend_px: float


class Shadow(NamedTuple):
    strength: float
    across_px: float
    down_px: float
    sigma_px: float
    colour: list[int]


class Paint(NamedTuple):
    size_px: float
    edge_px: float
    shine: float
    tint: float
    shadow: Shadow


class Surface(NamedTuple):
    slope_x: np.ndarray
    slope_y: np.ndarray
    depth: np.ndarray


def _surface(alpha: NDArray[np.uint8], size_px: float, edge_px: float) -> Surface:
    letters = (alpha > LEAST_LETTER_ALPHA).astype(np.uint8)
    depth = cv2.distanceTransform(letters, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    in_from_edge = np.clip(depth / edge_px, 0, 1)
    height = np.sqrt(1 - (1 - in_from_edge) ** 2).astype(np.float32) * edge_px
    height = cv2.GaussianBlur(height, (0, 0), SMOOTHING_SHARE * size_px)
    rise_x = cv2.Sobel(height, cv2.CV_32F, 1, 0, scale=1 / 8)
    rise_y = cv2.Sobel(height, cv2.CV_32F, 0, 1, scale=1 / 8)
    length = np.sqrt(1 + rise_x**2 + rise_y**2)
    return Surface(rise_x / length, rise_y / length, depth)


Box = tuple[slice, slice]


def _box_round(alpha: NDArray[np.uint8], room: int) -> Box | None:
    rows, columns = (np.flatnonzero(alpha.any(axis=axis)) for axis in (1, 0))
    if not rows.size:
        return None
    height, width = alpha.shape
    return reached(
        (columns[0] - room, rows[0] - room),
        (columns[-1] + 1 + room, rows[-1] + 1 + room),
        (width, height),
    )


def _read_from(along: np.ndarray, shift: np.ndarray, side: int) -> np.ndarray:
    scaled = np.floor(SHOT_SCALE * (along + shift) + 1)
    inside: np.ndarray = np.clip(scaled, 0, SHOT_SCALE * side - 1)
    return inside


def _shape_picture(rgba: np.ndarray, shape: Shape) -> np.ndarray:
    height, width = rgba.shape[:2]
    planes = np.zeros((3, height, width), np.uint16)
    alpha = rgba[..., 3]
    box = _box_round(alpha, math.ceil(3 * SMOOTHING_SHARE * shape.size_px) + 2)
    if box is None:
        return planes
    rows, columns = box
    surface = _surface(alpha[box], shape.size_px, shape.edge_px)
    across = np.arange(columns.start, columns.stop, dtype=np.float32)
    down = np.arange(rows.start, rows.stop, dtype=np.float32)[:, None]
    x_from = _read_from(across, shape.bend_px * surface.slope_x, width)
    y_from = _read_from(down, shape.bend_px * surface.slope_y, height)
    # gbrp16 holds its planes in the order green, blue, red.
    planes[0][box] = x_from
    planes[1][box] = y_from
    planes[2][box] = alpha[box].astype(np.uint16) * 257
    return planes


class _Coat:
    def __init__(self, colour: np.ndarray, alpha: np.ndarray) -> None:
        self.premultiplied = colour * alpha[..., None]
        self.alpha = alpha

    def add(self, level: int, alpha: np.ndarray) -> None:
        under = (1 - alpha)[..., None]
        self.premultiplied = self.premultiplied * under + level * alpha[..., None]
        self.alpha = self.alpha * (1 - alpha) + alpha


def _lit_edges(surface: Surface, rgb: np.ndarray, paint: Paint, light: float) -> _Coat:
    slope_x, slope_y = surface.slope_x, surface.slope_y
    cos, sin = math.cos(math.radians(light)), math.sin(math.radians(light))
    # The slope is the rise over sqrt(1 + rise^2), so this is the normal's height.
    flat = np.sqrt(np.clip(1 - slope_x**2 - slope_y**2, 0, 1))
    towards = -(slope_x * cos + slope_y * sin) * LIGHT_ACROSS
    facing = np.clip(towards + flat * LIGHT_TOWARDS, 0, 1)
    back = np.clip(flat * LIGHT_TOWARDS - towards, 0, 1)
    steep = 1 - flat
    on_edge = np.clip(steep * 3, 0, 1)
    shine = np.clip(facing**9 * 1.15 + back**14 * 0.6, 0, 1) * on_edge * paint.shine
    dark = np.clip(steep - 0.25, 0, 1) * (1 - facing) * 0.45
    lit = -(slope_x * cos + slope_y * sin) / (np.hypot(slope_x, slope_y) + 1e-3)
    line = np.clip(RIM_SHARE * paint.size_px - (surface.depth - 1), 0, 1)
    rim_light = 0.22 + 0.75 * np.clip(lit, 0, 1) ** 2 + 0.4 * np.clip(-lit, 0, 1) ** 2
    rim = line * np.clip(rim_light, 0, 1) * paint.shine
    coat = _Coat(rgb, np.full(flat.shape, paint.tint, np.float32))
    coat.add(0, dark)
    coat.add(255, shine)
    coat.add(255, rim)
    return coat


def _edge_coverage(alpha: np.ndarray) -> np.ndarray:
    fullest_near = cv2.dilate(alpha, np.ones((3, 3), np.uint8))
    covered: np.ndarray = alpha / np.maximum(fullest_near, 1).astype(np.float32)
    return covered


def _cast_shadow(alpha: np.ndarray, shadow: Shadow) -> np.ndarray:
    moved = np.array([[1, 0, shadow.across_px], [0, 1, shadow.down_px]], np.float32)
    cast = cv2.warpAffine(alpha.astype(np.float32) / 255, moved, alpha.shape[::-1])
    if shadow.sigma_px:
        cast = cv2.GaussianBlur(cast, (0, 0), shadow.sigma_px)
    strength: np.ndarray = cast * shadow.strength
    return strength


def _shadow_room(shadow: Shadow) -> int:
    if not shadow.strength:
        return 0
    moved = max(abs(shadow.across_px), abs(shadow.down_px))
    return math.ceil(moved + 3 * shadow.sigma_px)


def _paint_picture(rgba: np.ndarray, paint: Paint, light: float) -> np.ndarray:
    painted = np.zeros_like(rgba)
    room = math.ceil(3 * SMOOTHING_SHARE * paint.size_px) + 2
    box = _box_round(rgba[..., 3], room + _shadow_room(paint.shadow))
    if box is None:
        return painted
    crop = rgba[box]
    alpha = crop[..., 3]
    surface = _surface(alpha, paint.size_px, paint.edge_px)
    coat = _lit_edges(surface, crop[..., :3].astype(np.float32), paint, light)
    own = alpha.astype(np.float32) / 255
    premultiplied = coat.premultiplied * own[..., None]
    covering = coat.alpha * own
    if paint.shadow.strength:
        outside = _cast_shadow(alpha, paint.shadow) * (1 - _edge_coverage(alpha))
        premultiplied += np.array(paint.shadow.colour, np.float32) * outside[..., None]
        covering = covering + outside
    colour = premultiplied / np.maximum(covering, 1e-6)[..., None]
    painted[box] = np.rint(np.clip(np.dstack([colour, covering * 255]), 0, 255))
    return painted


def _drawn_once_while_unchanged[P](
    text: Path,
    size: tuple[int, int],
    poses: Sequence[P],
    draw: Callable[[np.ndarray, P], np.ndarray],
) -> Iterator[bytes]:
    before: tuple[bytes, P, bytes] | None = None
    for frame, pose in zip(decode_rgba_frames(text, size), poses, strict=True):
        if before is None or before[1] != pose or before[0] != frame:
            rgba = np.frombuffer(frame, np.uint8).reshape(size[1], size[0], 4)
            before = (frame, pose, draw(rgba, pose).tobytes())
        yield before[2]


def shape_layer(
    text: Path,
    shape: Shape,
    size: tuple[int, int],
    fps: float,
    frames: int,
    cache: Path,
) -> Path:
    pictures = _drawn_once_while_unchanged(text, size, [shape] * frames, _shape_picture)
    made_from = [text.name, shape, size, fps, VERSION]
    return cached_layer(
        "glass-shape", made_from, pictures, size, fps, cache, "gbrp16le"
    )


def paint_layer(
    text: Path,
    paint: Paint,
    lights: list[float],
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    def draw(rgba: np.ndarray, light: float) -> np.ndarray:
        return _paint_picture(rgba, paint, light)

    pictures = _drawn_once_while_unchanged(text, size, lights, draw)
    made_from = [text.name, paint, lights, size, fps, VERSION]
    return cached_layer("glass-paint", made_from, pictures, size, fps, cache, "rgba")
