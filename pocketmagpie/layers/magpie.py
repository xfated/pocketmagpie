import math
from functools import cache
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, drawn_once_while_held, reached
from pocketmagpie.layers.magpie_motion import Bird, Point

VERSION = 2
SUBPIXEL_BITS = 4
CURVE_POINTS = 32
CIRCLE_POINTS = 40
FINEST_SUPERSAMPLING = 4
MOST_SUPERSAMPLED_PIXELS = 4_000_000

# Logo coordinates from here on: these fit the shapes in signoff.json.
PIVOT = np.array((108.0, 140.0))
WING_ROOT = np.array((104.0, 84.0))
BLADE = ((22, -6), (20, 52), (-22, 104), (-92, 124), (-70, 92), (-56, 40))
BLADE_SLIT = ((-26, 34), (-28, 62), (-46, 88), (-76, 108), (-64, 82), (-52, 52))
FAR_WING_OFFSET = np.array((20.0, -6.0))
FAR_WING_SCALE = 0.86
LEAST_SPREAD = 0.2
SHADOW_WIDTH_UNITS, SHADOW_HEIGHT_UNITS = 120, 14
SHADOW_BEHIND_UNITS, SHADOW_BELOW_UNITS = 13, 2
SHADOW_SIGMA_UNITS = 4.4

Points = NDArray[np.float64]
Mask = NDArray[np.uint8]
Affine = tuple[float, float, float, float, float, float]
STILL: Affine = (1, 0, 0, 0, 1, 0)


class Silhouette(NamedTuple):
    body: Points
    slit: Points
    belly_line: Points


class Look(NamedTuple):
    soft_sigma: float
    opacity: float
    shadow: float


class Frame(NamedTuple):
    birds: tuple[Bird, ...]
    pixels_per_unit: float
    faces_left: bool
    scene: Affine


class Paint(NamedTuple):
    value: int
    points: Points


def silhouette() -> Silhouette:
    # Deferred: signoff imports compose, which imports the effects and so this module.
    from pocketmagpie.signoff import shapes

    return Silhouette(*shapes().bird)


@cache
def standing_height_units() -> float:
    return float(np.ptp(np.concatenate(silhouette())[:, 1]))


def _cubic(start: Points, first: Points, second: Points, end: Points) -> Points:
    t = np.linspace(0, 1, CURVE_POINTS)[:, None]
    points = (
        (1 - t) ** 3 * start
        + 3 * (1 - t) ** 2 * t * first
        + 3 * (1 - t) * t**2 * second
        + t**3 * end
    )
    return np.asarray(points)


def _blade(outline: tuple[tuple[int, int], ...], flap: float) -> Points:
    spread = flap
    if abs(flap) < LEAST_SPREAD:
        spread = math.copysign(LEAST_SPREAD, flap or 1)
    a, b, c, d, e, f = np.array(outline, float) * (1, -spread)
    return np.concatenate([_cubic(a, b, c, d), _cubic(d, e, f, a)])


def _parts(flap: float | None) -> list[Paint]:
    body, slit, belly_line = silhouette()
    standing = [Paint(255, body), Paint(255, belly_line)]
    if flap is None:
        return [*standing, Paint(0, slit)]
    far = _blade(BLADE, flap * 0.8 + 0.12) * FAR_WING_SCALE
    return [
        Paint(255, far + WING_ROOT + FAR_WING_OFFSET),
        *standing,
        Paint(255, _blade(BLADE, flap) + WING_ROOT),
        Paint(0, _blade(BLADE_SLIT, flap) + WING_ROOT),
    ]


def _leaning(points: Points, degrees: float) -> Points:
    turn = math.radians(degrees)
    cos, sin = math.cos(turn), math.sin(turn)
    return np.asarray((points - PIVOT) @ np.array([[cos, sin], [-sin, cos]]))


def _on_screen(points: Points, bird: Bird, frame: Frame) -> Points:
    across = -frame.pixels_per_unit if frame.faces_left else frame.pixels_per_unit
    placed = points * (across, frame.pixels_per_unit) + (bird.x, bird.y)
    scene = np.array(frame.scene).reshape(2, 3)
    return np.asarray(placed @ scene[:, :2].T + scene[:, 2])


def placed_parts(bird: Bird, frame: Frame) -> list[Paint]:
    lowest = _leaning(silhouette().belly_line, bird.lean)[:, 1].max()
    down = (0, -lowest - bird.above)
    return [
        Paint(value, _on_screen(_leaning(points, bird.lean) + down, bird, frame))
        for value, points in _parts(bird.flap)
    ]


def _fill(drawn: Mask, value: int, points: Points, origin: Point, fine: int) -> None:
    corners = (points - origin) * fine - 0.5
    exact = np.round(corners * 2**SUBPIXEL_BITS).astype(np.int32)
    cv2.fillPoly(drawn, [exact], value, cv2.LINE_8, SUBPIXEL_BITS)


def _covered(parts: list[Paint], origin: Point, size: tuple[int, int]) -> Mask:
    width, height = size
    fine = FINEST_SUPERSAMPLING
    while fine > 1 and width * height * fine**2 > MOST_SUPERSAMPLED_PIXELS:
        fine -= 1
    drawn = np.zeros((height * fine, width * fine), np.uint8)
    for value, points in parts:
        _fill(drawn, value, points, origin, fine)
    return np.asarray(cv2.resize(drawn, size, interpolation=cv2.INTER_AREA), np.uint8)


def _window(
    points: list[Points], pad: float, size: tuple[int, int]
) -> tuple[slice, slice]:
    everything = np.concatenate(points)
    return reached(
        (everything.min(0) - pad).tolist(), (everything.max(0) + pad).tolist(), size
    )


def _finished(
    size: tuple[int, int],
    window: tuple[slice, slice],
    mask: NDArray[np.float32],
    sigma: float,
    strength: float,
) -> Mask:
    drawn = np.zeros((size[1], size[0]), np.uint8)
    if sigma > 0:
        mask = np.asarray(cv2.GaussianBlur(mask, (0, 0), sigma), np.float32)
    drawn[window] = np.clip(np.rint(mask * strength), 0, 255).astype(np.uint8)
    return drawn


def picture(frame: Frame, look: Look, size: tuple[int, int]) -> Mask:
    birds = [placed_parts(bird, frame) for bird in frame.birds]
    points = [part.points for parts in birds for part in parts]
    rows, columns = _window(points, 3 * look.soft_sigma + 2, size)
    width, height = columns.stop - columns.start, rows.stop - rows.start
    if not width or not height:
        return np.zeros((size[1], size[0]), np.uint8)
    origin = (columns.start, rows.start)
    total = sum(
        (
            _covered(parts, origin, (width, height)).astype(np.float32)
            for parts in birds
        ),
        start=np.zeros((height, width), np.float32),
    )
    mean = np.asarray(total / len(birds), np.float32)
    return _finished(size, (rows, columns), mean, look.soft_sigma, look.opacity)


def shadow(frame: Frame, look: Look, size: tuple[int, int]) -> Mask:
    bird = frame.birds[0]
    angles = np.linspace(0, math.tau, CIRCLE_POINTS, endpoint=False)
    ellipse = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    ellipse *= (SHADOW_WIDTH_UNITS / 2, SHADOW_HEIGHT_UNITS / 2)
    ellipse += (-SHADOW_BEHIND_UNITS, SHADOW_BELOW_UNITS)
    placed = _on_screen(ellipse, bird, frame)
    sigma = SHADOW_SIGMA_UNITS * frame.pixels_per_unit
    rows, columns = _window([placed], 3 * sigma + 2, size)
    width, height = columns.stop - columns.start, rows.stop - rows.start
    strength = look.shadow * bird.on_the_ground * look.opacity
    if not width or not height or strength <= 0:
        return np.zeros((size[1], size[0]), np.uint8)
    origin = (columns.start, rows.start)
    flat = _covered([Paint(255, placed)], origin, (width, height))
    return _finished(size, (rows, columns), flat.astype(np.float32), sigma, strength)


def layer(
    look: Look, frames: list[Frame], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    logo = [contour.tolist() for contour in silhouette()]
    return cached_layer(
        "magpie",
        [logo, look, frames, size, fps, VERSION],
        drawn_once_while_held(frames, lambda frame: picture(frame, look, size)),
        size,
        fps,
        cache,
    )


def shadow_layer(
    look: Look, frames: list[Frame], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    return cached_layer(
        "magpie-shadow",
        [look, frames, size, fps, VERSION],
        drawn_once_while_held(frames, lambda frame: shadow(frame, look, size)),
        size,
        fps,
        cache,
    )
