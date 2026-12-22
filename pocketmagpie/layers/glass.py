import math
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, drawn_once_while_held, reached
from pocketmagpie.tools import decode_rgba_frames

VERSION = 3
# ffmpeg's remap takes the nearest pixel, so it reads from the shot scaled up this much.
SHOT_SCALE = 2
LEAST_ALPHA_OF_A_NEARLY_GONE_LETTER = 4
OUTLINE_SCALE = 2
# Constants of the look, taken from a prototype on 1080x1920 frames.
REFRACTIVE_INDEX = 1.5
SMOOTHING_SHARE = 0.014
RIM_SHARE = 0.012
GLOW_SHARE = 0.035
# A rim that covers fewer pixels than this is lit on enlarged letters and averaged down, or
# it breaks into dots. Enlarging further than the limit costs too much memory.
LEAST_RIM_SAMPLES = 2
MOST_LIGHT_SCALE = 3
# A stroke narrower than this share of the font size, or than the pixels, has no room for
# two rims, so it is lit as one outline. Chosen by eye on Inter Thin at 720x1280 to
# 1080x1920; larger shares reach the hairlines of bold serif letters.
HAIR_SHARE = 0.02
LEAST_HAIR_PX = 3
HAIR_SHINE = 0.45
RISE_TOO_FLAT_TO_FACE_ANYWHERE = 0.02

SHIFT_AT_A_WALL = 1 / math.sqrt(REFRACTIVE_INDEX**2 - 1)


class Shape(NamedTuple):
    size_px: float
    edge_px: float
    bend_px: float
    fringe: float
    blur_px: float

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
    blur_px: float
    shine: float
    tint: float
    shadow: Shadow


class Surface(NamedTuple):
    outward_x: np.ndarray
    outward_y: np.ndarray
    steepness: np.ndarray
    depth: np.ndarray


def _square(side: int) -> NDArray[np.uint8]:
    return np.ones((side, side), np.uint8)


def _fullest_near(
    alpha: NDArray[np.uint8], edge_px: float, blur_px: float
) -> NDArray[np.uint8]:
    reach = max(1, round(edge_px / 2 + blur_px))
    fullest: NDArray[np.uint8] = cv2.dilate(alpha, _square(2 * reach + 1)).astype(
        np.uint8
    )
    return fullest


def _enlarged(
    picture: NDArray[np.uint8], scale: int, how: int = cv2.INTER_LINEAR
) -> NDArray[np.uint8]:
    larger = cv2.resize(picture, None, fx=scale, fy=scale, interpolation=how)
    return larger.astype(np.uint8)


def _averaged_down(picture: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    height, width = size
    shrunk: np.ndarray = cv2.resize(
        picture, (width, height), interpolation=cv2.INTER_AREA
    )
    return shrunk


def _depth_inside(
    alpha: NDArray[np.uint8], fullest: NDArray[np.uint8], samples: int
) -> np.ndarray:
    scale = max(OUTLINE_SCALE, samples)
    fine = _enlarged(alpha, scale)
    fullest_fine = _enlarged(fullest, scale, cv2.INTER_NEAREST)
    letters = (fine > LEAST_ALPHA_OF_A_NEARLY_GONE_LETTER) & (fine > fullest_fine // 2)
    depth = cv2.distanceTransform(
        letters.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
    )
    height, width = alpha.shape
    return _averaged_down(depth, (height * samples, width * samples)) * (
        samples / scale
    )


def _surface(
    alpha: NDArray[np.uint8],
    fullest: NDArray[np.uint8],
    size_px: float,
    edge_px: float,
    samples: int = 1,
) -> Surface:
    depth = _depth_inside(alpha, fullest, samples)
    in_from_edge = np.clip(depth / (edge_px * samples), 0, 1)
    dome = np.cbrt(1 - (1 - in_from_edge) ** 3).astype(np.float32) * edge_px * samples
    height = cv2.GaussianBlur(dome, (0, 0), SMOOTHING_SHARE * size_px * samples)
    rise_x = cv2.Sobel(height, cv2.CV_32F, 1, 0, scale=1 / 8)
    rise_y = cv2.Sobel(height, cv2.CV_32F, 0, 1, scale=1 / 8)
    steepness = np.hypot(rise_x, rise_y)
    facing = steepness + RISE_TOO_FLAT_TO_FACE_ANYWHERE
    return Surface(-rise_x / facing, -rise_y / facing, steepness, depth)


def _refracted(steepness: np.ndarray) -> np.ndarray:
    turn = np.arctan(steepness)
    bent: np.ndarray = np.tan(turn - np.arcsin(np.sin(turn) / REFRACTIVE_INDEX))
    return bent / SHIFT_AT_A_WALL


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
    fullest = _fullest_near(alpha[box], shape.edge_px, shape.blur_px)
    surface = _surface(alpha[box], fullest, shape.size_px, shape.edge_px)
    covered = alpha[box] > LEAST_ALPHA_OF_A_NEARLY_GONE_LETTER
    opacity = np.where(covered, fullest, 0) / np.float32(255)
    bend = shape.bend_px * _refracted(surface.steepness) * opacity
    across = np.arange(columns.start, columns.stop, dtype=np.float32)
    down = np.arange(rows.start, rows.stop, dtype=np.float32)[:, None]
    tiles[0][box] = alpha[box].astype(np.uint16) * 257
    for n, spread in enumerate(shape.spreads):
        inwards = -bend * spread
        tiles[1 + 2 * n][box] = _read_from(across, inwards * surface.outward_x, width)
        tiles[2 + 2 * n][box] = _read_from(down, inwards * surface.outward_y, height)
    return tiles


class _Coat:
    def __init__(self, colour: np.ndarray, alpha: np.ndarray) -> None:
        self.premultiplied = colour * alpha[..., None]
        self.alpha = alpha

    def add(self, level: int, alpha: np.ndarray) -> None:
        under = (1 - alpha)[..., None]
        self.premultiplied = self.premultiplied * under + level * alpha[..., None]
        self.alpha = self.alpha * (1 - alpha) + alpha


def _dark_and_light(
    surface: Surface, size_px: float, light: float
) -> tuple[np.ndarray, np.ndarray]:
    cos, sin = math.cos(math.radians(light)), math.sin(math.radians(light))
    facing = surface.outward_x * cos + surface.outward_y * sin
    lit, back = np.clip(facing, 0, 1), np.clip(-facing, 0, 1)
    inside = surface.depth > 0
    slope = surface.steepness / np.sqrt(1 + surface.steepness**2)
    glow = np.exp(-surface.depth / (GLOW_SHARE * size_px)) * slope * inside
    width = RIM_SHARE * size_px
    rim = np.exp(-(((surface.depth - 0.8 * width) / (0.75 * width)) ** 2)) * inside
    dark = glow * (0.10 + 0.32 * (1 - lit) * (1 - back))
    shine = rim * (0.07 + 1.1 * lit**2.5 + 0.85 * back**3)
    shine += glow * (0.95 * lit**3 + 0.5 * back**4)
    return dark, np.clip(shine, 0, 1)


def _light_scale(size_px: float) -> int:
    return min(MOST_LIGHT_SCALE, math.ceil(LEAST_RIM_SAMPLES / (RIM_SHARE * size_px)))


def _over_the_covered_part(
    dark_and_shine: tuple[np.ndarray, ...], inside: np.ndarray, size: tuple[int, int]
) -> list[np.ndarray]:
    covered = _averaged_down(inside.astype(np.float32), size)
    return [
        _averaged_down(each.astype(np.float32), size) / np.maximum(covered, 1e-6)
        for each in dark_and_shine
    ]


def _hair_share(alpha: NDArray[np.uint8], size_px: float) -> np.ndarray:
    side = max(LEAST_HAIR_PX, round(HAIR_SHARE * size_px))
    wide = cv2.morphologyEx(alpha, cv2.MORPH_OPEN, _square(side))
    by_a_wide_part = cv2.dilate(wide, _square(3))
    hair = cv2.subtract(alpha, by_a_wide_part).astype(np.float32)
    share: np.ndarray = hair / np.maximum(alpha, 1)
    return share


def _lit_edges(
    alpha: NDArray[np.uint8], rgb: np.ndarray, paint: Paint, light: float
) -> _Coat:
    samples = _light_scale(paint.size_px)
    fullest = _fullest_near(alpha, paint.edge_px, paint.blur_px)
    surface = _surface(alpha, fullest, paint.size_px, paint.edge_px, samples)
    dark, shine = _dark_and_light(surface, paint.size_px * samples, light)
    if samples > 1:
        inside, size = surface.depth > 0, alpha.shape
        dark, shine = _over_the_covered_part((dark, shine), inside, size)
    hair = _hair_share(alpha, paint.size_px)
    shine = np.maximum(shine, HAIR_SHINE * hair)
    coat = _Coat(rgb, np.full(alpha.shape, paint.tint, np.float32))
    coat.add(0, dark * (1 - hair) * paint.shine)
    coat.add(255, shine * paint.shine)
    return coat


def _edge_coverage(alpha: np.ndarray) -> np.ndarray:
    fullest_near = cv2.dilate(alpha, _square(3))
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
    coat = _lit_edges(alpha, crop[..., :3].astype(np.float32), paint, light)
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


def _as_picture(frame: bytes, size: tuple[int, int]) -> np.ndarray:
    return np.frombuffer(frame, np.uint8).reshape(size[1], size[0], 4)


def shape_layer(
    text: Path, shape: Shape, size: tuple[int, int], fps: float, cache: Path
) -> Path:
    def draw(frame: bytes) -> np.ndarray:
        return _shape_picture(_as_picture(frame, size), shape)

    pictures = drawn_once_while_held(decode_rgba_frames(text, size), draw)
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
    def draw(lit: tuple[bytes, float]) -> np.ndarray:
        frame, light = lit
        return _paint_picture(_as_picture(frame, size), paint, light)

    frames = zip(decode_rgba_frames(text, size), lights, strict=True)
    pictures = drawn_once_while_held(frames, draw)
    made_from = [text.name, paint, lights, size, fps, VERSION]
    return cached_layer("glass-paint", made_from, pictures, size, fps, cache, "rgba")
