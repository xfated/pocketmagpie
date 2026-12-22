import math
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, reached
from pocketmagpie.tools import decode_rgba_frames

VERSION = 2
# ffmpeg's remap takes the nearest pixel, so it reads from the shot scaled up this much.
SHOT_SCALE = 2
# Low, so that a letter that is nearly gone still has its shape.
LEAST_LETTER_ALPHA = 4
# The outline is found on the letters scaled up this much, or the rim is jagged.
OUTLINE_SCALE = 2
# Constants of the look, taken from a prototype on 1080x1920 frames; shares of the font size.
REFRACTIVE_INDEX = 1.5
SMOOTHING_SHARE = 0.014
RIM_SHARE = 0.012
# A thinner rim breaks up into dots, so the prototype held it at this many pixels.
LEAST_RIM_PX = 1.5
GLOW_SHARE = 0.035
# Where the glass is this flat the edge faces nowhere, or thin letters come out speckled.
FLAT_RISE = 0.02

# The shift where the edge is as steep as a wall.
MOST_BENT = 1 / math.sqrt(REFRACTIVE_INDEX**2 - 1)


class Shape(NamedTuple):
    size_px: float
    edge_px: float
    bend_px: float
    fringe: float

    @property
    def spreads(self) -> tuple[float, ...]:
        if not (self.fringe and self.bend_px):
            return (1.0,)
        return (1 - self.fringe, 1.0, 1 + self.fringe)

    @property
    def tiles(self) -> int:
        return 1 + 2 * len(self.spreads)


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
    out_x: np.ndarray
    out_y: np.ndarray
    steepness: np.ndarray
    depth: np.ndarray


def _fullest_of_each_letter(alpha: NDArray[np.uint8]) -> NDArray[np.uint8]:
    count, letter = cv2.connectedComponents(
        (alpha > LEAST_LETTER_ALPHA).astype(np.uint8)
    )
    fullest = np.zeros(count, np.uint8)
    np.maximum.at(fullest, letter.ravel().astype(np.intp), alpha.ravel())
    fullest[0] = 255
    each: NDArray[np.uint8] = fullest[letter]
    return each


def _depth_inside(alpha: NDArray[np.uint8], fullest: NDArray[np.uint8]) -> np.ndarray:
    fine = cv2.resize(alpha, None, fx=OUTLINE_SCALE, fy=OUTLINE_SCALE)
    fullest_fine = cv2.resize(
        fullest,
        (fine.shape[1], fine.shape[0]),
        interpolation=cv2.INTER_NEAREST,
    )
    letters = (fine > LEAST_LETTER_ALPHA) & (fine > fullest_fine // 2)
    depth = cv2.distanceTransform(
        letters.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
    )
    height, width = alpha.shape
    shrunk = cv2.resize(depth, (width, height), interpolation=cv2.INTER_AREA)
    inside: np.ndarray = shrunk / OUTLINE_SCALE
    return inside


def _surface(
    alpha: NDArray[np.uint8],
    fullest: NDArray[np.uint8],
    size_px: float,
    edge_px: float,
) -> Surface:
    depth = _depth_inside(alpha, fullest)
    in_from_edge = np.clip(depth / edge_px, 0, 1)
    dome = np.cbrt(1 - (1 - in_from_edge) ** 3).astype(np.float32) * edge_px
    height = cv2.GaussianBlur(dome, (0, 0), SMOOTHING_SHARE * size_px)
    rise_x = cv2.Sobel(height, cv2.CV_32F, 1, 0, scale=1 / 8)
    rise_y = cv2.Sobel(height, cv2.CV_32F, 0, 1, scale=1 / 8)
    steepness = np.hypot(rise_x, rise_y)
    facing = steepness + FLAT_RISE
    return Surface(-rise_x / facing, -rise_y / facing, steepness, depth)


def _refracted(steepness: np.ndarray) -> np.ndarray:
    turn = np.arctan(steepness)
    bent: np.ndarray = np.tan(turn - np.arcsin(np.sin(turn) / REFRACTIVE_INDEX))
    return bent / MOST_BENT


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
    tiles = np.zeros((shape.tiles, height, width), np.uint16)
    alpha = rgba[..., 3]
    box = _box_round(alpha, _smoothing_room(shape.size_px))
    if box is None:
        return tiles
    rows, columns = box
    fullest = _fullest_of_each_letter(alpha[box])
    surface = _surface(alpha[box], fullest, shape.size_px, shape.edge_px)
    opacity = np.where(alpha[box] > LEAST_LETTER_ALPHA, fullest, 0) / np.float32(255)
    bend = shape.bend_px * _refracted(surface.steepness) * opacity
    across = np.arange(columns.start, columns.stop, dtype=np.float32)
    down = np.arange(rows.start, rows.stop, dtype=np.float32)[:, None]
    tiles[0][box] = alpha[box].astype(np.uint16) * 257
    for n, spread in enumerate(shape.spreads):
        inwards = -bend * spread
        tiles[1 + 2 * n][box] = _read_from(across, inwards * surface.out_x, width)
        tiles[2 + 2 * n][box] = _read_from(down, inwards * surface.out_y, height)
    return tiles


class _Coat:
    def __init__(self, colour: np.ndarray, alpha: np.ndarray) -> None:
        self.premultiplied = colour * alpha[..., None]
        self.alpha = alpha

    def add(self, level: int, alpha: np.ndarray) -> None:
        under = (1 - alpha)[..., None]
        self.premultiplied = self.premultiplied * under + level * alpha[..., None]
        self.alpha = self.alpha * (1 - alpha) + alpha


def _lit_edges(surface: Surface, rgb: np.ndarray, paint: Paint, light: float) -> _Coat:
    cos, sin = math.cos(math.radians(light)), math.sin(math.radians(light))
    facing = surface.out_x * cos + surface.out_y * sin
    lit, back = np.clip(facing, 0, 1), np.clip(-facing, 0, 1)
    inside = surface.depth > 0
    slope = surface.steepness / np.sqrt(1 + surface.steepness**2)
    glow = np.exp(-surface.depth / (GLOW_SHARE * paint.size_px)) * slope * inside
    width = max(RIM_SHARE * paint.size_px, LEAST_RIM_PX)
    rim = np.exp(-(((surface.depth - 0.8 * width) / (0.75 * width)) ** 2)) * inside
    dark = glow * (0.10 + 0.32 * (1 - lit) * (1 - back))
    shine = rim * (0.07 + 1.1 * lit**2.5 + 0.85 * back**3)
    shine += glow * (0.95 * lit**3 + 0.5 * back**4)
    coat = _Coat(rgb, np.full(slope.shape, paint.tint, np.float32))
    coat.add(0, dark * paint.shine)
    coat.add(255, np.clip(shine, 0, 1) * paint.shine)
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


def _smoothing_room(size_px: float) -> int:
    return math.ceil(3 * SMOOTHING_SHARE * size_px) + 2


def _shadow_room(shadow: Shadow) -> int:
    if not shadow.strength:
        return 0
    moved = max(abs(shadow.across_px), abs(shadow.down_px))
    return math.ceil(moved + 3 * shadow.sigma_px)


def _paint_picture(rgba: np.ndarray, paint: Paint, light: float) -> np.ndarray:
    painted = np.zeros_like(rgba)
    room = _smoothing_room(paint.size_px) + _shadow_room(paint.shadow)
    box = _box_round(rgba[..., 3], room)
    if box is None:
        return painted
    crop = rgba[box]
    alpha = crop[..., 3]
    fullest = _fullest_of_each_letter(alpha)
    surface = _surface(alpha, fullest, paint.size_px, paint.edge_px)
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
    stacked = (size[0], size[1] * shape.tiles)
    return cached_layer(
        "glass-shape", made_from, pictures, stacked, fps, cache, "gray16le"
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
