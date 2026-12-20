import math
from collections.abc import Iterator
from pathlib import Path
from typing import Literal, NamedTuple

import numpy as np

from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_gray_frames

VERSION = 1
FLAT_SLOPE = 1e-9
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


def _reach(
    centre: tuple[float, float], far: float, size: tuple[int, int]
) -> tuple[slice, slice]:
    (centre_x, centre_y), (width, height) = centre, size
    left = max(0, math.floor(centre_x - far))
    right = min(width, math.ceil(centre_x + far))
    top = max(0, math.floor(centre_y - far))
    bottom = min(height, math.ceil(centre_y + far))
    return slice(top, max(top, bottom)), slice(left, max(left, right))


def alpha(form: Form, pose: Pose, size: tuple[int, int]) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    centre_x, centre_y = _centre(form, pose)
    far = math.hypot(pose.half_width, pose.half_height) + form.soft_edge
    rows, columns = _reach((centre_x, centre_y), far, size)
    if (
        not _visible(form, pose)
        or rows.start == rows.stop
        or columns.start == columns.stop
    ):
        return drawn
    ys, xs = np.mgrid[rows, columns].astype(np.float32) + 0.5
    dx, dy = xs - centre_x, ys - centre_y
    turn = math.radians(pose.degrees)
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
    drawn[rows, columns] = np.rint(shown * 255).astype(np.uint8)
    return drawn


def _frames(form: Form, poses: list[Pose], size: tuple[int, int]) -> Iterator[bytes]:
    before: tuple[Pose, bytes] | None = None
    for pose in poses:
        if before is None or before[0] != pose:
            before = (pose, alpha(form, pose, size).tobytes())
        yield before[1]


def layer(
    form: Form, poses: list[Pose], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    made = short_fingerprint([form, poses, size, fps, VERSION], 24)
    output = cache / f"shape-{made}.mkv"
    if output.exists():
        return output
    refuse_links(output)
    cache.mkdir(parents=True, exist_ok=True)
    encode_gray_frames(_frames(form, poses, size), size, fps, output)
    return output
