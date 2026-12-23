import math
from pathlib import Path
from typing import Literal, NamedTuple

import numpy as np

from pocketmagpie.keys import moved_in_a_frame
from pocketmagpie.layers import cached_layer, drawn_once_while_held, reached

VERSION = 1
FLAT_SLOPE = 1e-9
PIXELS_BETWEEN_SAMPLES = 1.5
SAMPLES_FOR_A_THICK_SHAPE = 32
MOST_SAMPLES = 256
MOST_SOFTENING_OF_THICKNESS = 1 / 8
Anchor = Literal["middle", "left", "right", "top", "bottom"]
ANCHOR_SIDES: dict[Anchor, tuple[int, int]] = {
    "middle": (0, 0),
    "left": (1, 0),
    "right": (-1, 0),
    "top": (0, 1),
    "bottom": (0, -1),
}


class Form(NamedTuple):
    kind: Literal["box", "ellipse"]
    anchor: Anchor
    corner: float
    fill: bool
    soft_edge: float
    sweep_from_degrees: float
    clockwise: bool


class Pose(NamedTuple):
    x: float
    y: float
    half_width: float
    half_height: float
    degrees: float
    line: float
    sweep: float
    opacity: float


def _centre(form: Form, pose: Pose) -> tuple[float, float]:
    side_x, side_y = ANCHOR_SIDES[form.anchor]
    across, down = side_x * pose.half_width, side_y * pose.half_height
    turn = math.radians(pose.degrees)
    return (
        pose.x + across * math.cos(turn) - down * math.sin(turn),
        pose.y + across * math.sin(turn) + down * math.cos(turn),
    )


def _ellipse_distance(u: np.ndarray, v: np.ndarray, pose: Pose) -> np.ndarray:
    across, down = pose.half_width, pose.half_height
    reach = np.hypot(u / across, v / down)
    slope = np.maximum(np.hypot(u / across**2, v / down**2), FLAT_SLOPE)
    at_centre = -min(across, down)
    distance: np.ndarray = np.where(reach > 0, reach * (reach - 1) / slope, at_centre)
    return distance


def _box_distance(
    u: np.ndarray, v: np.ndarray, pose: Pose, corner: float
) -> np.ndarray:
    radius = min(corner, pose.half_width, pose.half_height)
    qx = np.abs(u) - pose.half_width + radius
    qy = np.abs(v) - pose.half_height + radius
    outside = np.hypot(np.maximum(qx, 0), np.maximum(qy, 0))
    return outside + np.minimum(np.maximum(qx, qy), 0) - radius


def _visible(form: Form, pose: Pose) -> bool:
    sizes = (pose.half_width, pose.half_height, pose.sweep, pose.opacity)
    return min(sizes) > 0 and (form.fill or pose.line > 0)


Region = tuple[slice, slice]


# The ellipse's distance is a first estimate, which shows soft pixels outside the ellipse's
# own box, so only a box is bounded tightly.
def _half_reach(form: Form, pose: Pose) -> tuple[float, float]:
    if form.kind == "ellipse":
        far = math.hypot(pose.half_width, pose.half_height) + form.soft_edge
        return far, far
    turn = math.radians(pose.degrees)
    cos, sin = abs(math.cos(turn)), abs(math.sin(turn))
    return (
        pose.half_width * cos + pose.half_height * sin + form.soft_edge,
        pose.half_width * sin + pose.half_height * cos + form.soft_edge,
    )


def _painted(
    form: Form, pose: Pose, size: tuple[int, int]
) -> tuple[Region, np.ndarray] | None:
    centre_x, centre_y = _centre(form, pose)
    turn = math.radians(pose.degrees)
    across, down = _half_reach(form, pose)
    rows, columns = reached(
        (centre_x - across, centre_y - down), (centre_x + across, centre_y + down), size
    )
    if (
        not _visible(form, pose)
        or rows.start == rows.stop
        or columns.start == columns.stop
    ):
        return None
    ys, xs = np.mgrid[rows, columns].astype(np.float32) + 0.5
    dx, dy = xs - centre_x, ys - centre_y
    u = dx * math.cos(turn) + dy * math.sin(turn)
    v = dy * math.cos(turn) - dx * math.sin(turn)
    if form.kind == "ellipse":
        distance = _ellipse_distance(u, v, pose)
    else:
        distance = _box_distance(u, v, pose, form.corner)
    if not form.fill:
        distance = np.abs(distance + pose.line / 2) - pose.line / 2
    shown = np.clip(0.5 - distance / form.soft_edge, 0, 1) * pose.opacity
    if pose.sweep < 1:
        way = 1 if form.clockwise else -1
        start = math.radians(form.sweep_from_degrees)
        swept = np.mod(way * (np.arctan2(u, -v) - start), 2 * math.pi)
        shown *= swept < pose.sweep * 2 * math.pi
    return (rows, columns), np.rint(shown * 255).astype(np.uint8)


def alpha(form: Form, pose: Pose, size: tuple[int, int]) -> np.ndarray:
    drawn = np.zeros(size[::-1], np.uint8)
    painted = _painted(form, pose, size)
    if painted:
        region, levels = painted
        drawn[region] = levels
    return drawn


class Exposure(NamedTuple):
    soft_edge: float
    poses: tuple[Pose, ...]


def _moved_in_a_frame(poses: list[Pose], number: int) -> Pose:
    around = poses[max(number - 1, 0) : number + 2]
    ways = zip(*around, strict=True)
    return Pose(*(moved_in_a_frame(way, min(number, 1)) for way in ways))


def _shifted(pose: Pose, moved: Pose, frames: float) -> Pose:
    return Pose(*(at + by * frames for at, by in zip(pose, moved, strict=True)))


def _corners(form: Form, pose: Pose) -> list[tuple[float, float]]:
    centre_x, centre_y = _centre(form, pose)
    turn = math.radians(pose.degrees)
    cos, sin = math.cos(turn), math.sin(turn)
    corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
    return [
        (
            centre_x + u * pose.half_width * cos - v * pose.half_height * sin,
            centre_y + u * pose.half_width * sin + v * pose.half_height * cos,
        )
        for u, v in corners
    ]


def _farthest_movement(form: Form, first: Pose, last: Pose) -> float:
    corners = zip(_corners(form, first), _corners(form, last), strict=True)
    of_the_box = max(math.dist(before, after) for before, after in corners)
    radius = max(last.half_width, last.half_height)
    of_the_sweep = abs(last.sweep - first.sweep) * 2 * math.pi * radius
    return max(of_the_box, of_the_sweep, abs(last.line - first.line))


def _thickness(form: Form, pose: Pose) -> float:
    across = 2 * min(pose.half_width, pose.half_height)
    return across if form.fill else min(across, pose.line)


# Each sample's soft edge is as wide as the step to the next, so that no edge repeats, and
# it is soft all round, so a thin shape needs shorter steps to stay as thin and as strong.
def _samples(form: Form, pose: Pose, movement: float) -> int:
    softening = _thickness(form, pose) * MOST_SOFTENING_OF_THICKNESS
    thick_step = min(movement / SAMPLES_FOR_A_THICK_SHAPE, softening)
    step = max(PIXELS_BETWEEN_SAMPLES, thick_step)
    return min(MOST_SAMPLES, math.ceil(movement / step))


def exposure(
    form: Form, poses: list[Pose], number: int, shutter_frames: float
) -> Exposure:
    pose = poses[number]
    moved = _moved_in_a_frame(poses, number)
    opens = max(-shutter_frames / 2, -number)
    closes = min(shutter_frames / 2, len(poses) - 1 - number)
    ends = (_shifted(pose, moved, opens), _shifted(pose, moved, closes))
    movement = _farthest_movement(form, *ends)
    if movement == 0:
        return Exposure(form.soft_edge, (pose,))
    count = _samples(form, pose, movement)
    each = (closes - opens) / count
    return Exposure(
        max(form.soft_edge, movement / count),
        tuple(_shifted(pose, moved, opens + (n + 0.5) * each) for n in range(count)),
    )


def _exposed(form: Form, seen: Exposure, size: tuple[int, int]) -> np.ndarray:
    softened = form._replace(soft_edge=seen.soft_edge)
    if len(seen.poses) == 1:
        return alpha(softened, seen.poses[0], size)
    total = np.zeros(size[::-1], np.float32)
    for pose in seen.poses:
        painted = _painted(softened, pose, size)
        if painted:
            region, levels = painted
            total[region] += levels
    averaged: np.ndarray = np.rint(total / len(seen.poses)).astype(np.uint8)
    return averaged


def layer(
    form: Form,
    poses: list[Pose],
    shutter_frames: float,
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    seen = [exposure(form, poses, n, shutter_frames) for n in range(len(poses))]
    return cached_layer(
        "shape",
        [form, seen if shutter_frames else poses, size, fps, VERSION],
        drawn_once_while_held(seen, lambda each: _exposed(form, each, size)),
        size,
        fps,
        cache,
    )
