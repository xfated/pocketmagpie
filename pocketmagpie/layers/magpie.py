import math
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, drawn_once_while_held, reached
from pocketmagpie.layers.magpie_assets import FEATHERS, TAIL_SEGMENTS, Bird, bird
from pocketmagpie.layers.magpie_motion import Plan, Pose, pose_at
from pocketmagpie.state import Seconds

VERSION = 3
# Of a 1/30 s frame whatever the fps, so the blur matches the look that was approved.
SHUTTER: Seconds = 0.85 / 30
SHUTTER_MOMENTS = 24
SEEN_FROM_ABOVE_DEGREES = 12
SUBPIXEL_BITS = 4
CURVE_STEPS = 8
CIRCLE_POINTS = 28
FINEST_SUPERSAMPLING = 4
COARSEST_SUPERSAMPLING = 2
MOST_SUPERSAMPLED_PIXELS = 3_000_000

Points = NDArray[np.float64]
Mask = NDArray[np.uint8]
Affine = tuple[float, float, float, float, float, float]
STILL: Affine = (1, 0, 0, 0, 1, 0)


class Place(NamedTuple):
    perch: tuple[float, float]
    pixels_per_unit: float
    faces_left_on_arrival: bool


class Look(NamedTuple):
    soft_sigma: float
    opacity: float


class Frame(NamedTuple):
    poses: tuple[Pose, ...]
    scene: Affine


def shutter_poses(plan: Plan, at: Seconds) -> tuple[Pose, ...]:
    return tuple(
        pose_at(plan, at - SHUTTER * (1 - n / (SHUTTER_MOMENTS - 1)))
        for n in range(SHUTTER_MOMENTS)
    )


def turned(pitch: float, roll: float, yaw: float) -> Points:
    a, b, c = (math.radians(n) for n in (pitch, roll, yaw))
    cos_a, sin_a = math.cos(a), math.sin(a)
    cos_b, sin_b = math.cos(b), math.sin(b)
    cos_c, sin_c = math.cos(c), math.sin(c)
    nose = np.array([[cos_a, -sin_a, 0], [sin_a, cos_a, 0], [0, 0, 1]])
    bank = np.array([[1, 0, 0], [0, cos_b, -sin_b], [0, sin_b, cos_b]])
    heading = np.array([[cos_c, 0, sin_c], [0, 1, 0], [-sin_c, 0, cos_c]])
    return np.asarray(heading @ nose @ bank)


def _seen(points: Points) -> Points:
    """Screen offsets, y down, of points that are x forward, y up, z to the viewer."""
    tilt = math.radians(SEEN_FROM_ABOVE_DEGREES)
    down = -(points[..., 1] * math.cos(tilt) + points[..., 2] * math.sin(tilt))
    return np.stack([points[..., 0], down], axis=-1)


def _rounded(corners: Points) -> Points:
    """A closed curve that passes near the corners, so feathers have no points."""
    middles = (corners + np.roll(corners, -1, 0)) / 2
    starts = np.roll(middles, 1, 0)
    s = np.linspace(0, 1, CURVE_STEPS, endpoint=False)[None, :, None]
    curve = (
        (1 - s) ** 2 * starts[:, None]
        + 2 * s * (1 - s) * corners[:, None]
        + s**2 * middles[:, None]
    )
    return np.asarray(curve.reshape(-1, 2))


def _circle(centre: Points, radius: float) -> Points:
    angles = np.linspace(0, math.tau, CIRCLE_POINTS, endpoint=False)
    return np.asarray(centre + radius * np.stack([np.cos(angles), np.sin(angles)], 1))


def _limb(joints: list[Points], radii: list[float]) -> list[Points]:
    shapes = [_circle(joints[0], radii[0])]
    for (start, first), (end, last) in pairwise(zip(joints, radii, strict=True)):
        shapes.append(_circle(end, last))
        run = end - start
        length = math.hypot(*run)
        if length > 1e-3:
            across = np.array([-run[1], run[0]]) / length
            shapes.append(
                np.array(
                    [
                        start + across * first,
                        end + across * last,
                        end - across * last,
                        start - across * first,
                    ]
                )
            )
    return shapes


def _wing(made: Bird, side: int, pose: Pose) -> Points:
    wing = made.wing

    def pointing(up: float, back: float) -> Points:
        u, b = math.radians(up), math.radians(back)
        return np.array(
            [-math.sin(b), math.cos(b) * math.sin(u), side * math.cos(b) * math.cos(u)]
        )

    mirrored = np.array([1, 1, side])
    root = np.array(wing.shoulder) * mirrored
    wrist = root + wing.arm * pointing(pose.arm, -14 + 30 * pose.flex)
    leading = 8 + 58 * pose.flex
    tips = []
    for k in np.linspace(0, 1, FEATHERS):
        up = pose.hand * (1 - k * 0.25) + pose.arm * k * 0.25
        taper = (wing.longest_feather - wing.shortest_feather) * k**0.8
        span = wing.longest_feather - taper
        tips.append(wrist + pointing(up, leading + (84 - leading) * k) * span)
    trail = root - np.array([wing.back, 0, 0]) + 7 * pointing(pose.arm, 20)
    open_wing = np.array(
        [
            root + [3, 0, 0],
            (root + wrist) / 2 + [2.5, 0, 0],
            wrist + [1.5, 0, 0],
            *tips,
            (tips[-1] + trail) / 2 - [1, 0, 0],
            trail,
        ]
    )
    shut = np.array(wing.folded) * mirrored
    return np.asarray(open_wing * (1 - pose.fold) + shut * pose.fold)


def _tail(made: Bird, pose: Pose, body: Points) -> list[Points]:
    tail = made.tail
    at = body @ np.array([*tail.root, 0])
    spine, turns = [at], []
    for pitch, yaw in zip(pose.tail_pitch, pose.tail_yaw, strict=True):
        turn = turned(pitch, pose.roll * 0.6, yaw)
        at = at + turn @ np.array([-tail.segment, 0, 0])
        spine.append(at)
        turns.append(turn)
    turns.append(turns[-1])
    strips = []
    for axis, widths, fanned in (
        (1, tail.depth, tail.depth_fanned),
        (2, tail.width, tail.width_fanned),
    ):
        reach = [
            turn[:, axis] * (width + pose.fan * more)
            for turn, width, more in zip(turns, widths, fanned, strict=True)
        ]
        edge = [p + r for p, r in zip(spine, reach, strict=True)]
        other = [p - r for p, r in zip(spine, reach, strict=True)]
        strips.append(_rounded(_seen(np.array(edge + other[::-1]))))
    return strips


def _head(made: Bird, pose: Pose, neck_base: Points) -> tuple[Points, Points]:
    head = made.head
    reach = np.array([head.reach + head.stretch * pose.neck, 0, 0])
    at = neck_base + turned(pose.pitch * 0.55 + 30, 0, pose.yaw) @ reach
    aimed = turned(pose.head_pitch, 0, pose.yaw + pose.head_yaw)
    beak = np.array([[*point, 0] for point in head.beak]) @ aimed.T + at
    return at, _seen(beak)


class Legs(NamedTuple):
    feet: list[Points]
    shapes: list[Points]


def legs_of(made: Bird, pose: Pose, body: Points) -> Legs:
    """Offsets from where the body rests; a planted foot stays on the perch."""
    legs = made.legs
    moved = np.array([pose.x, -pose.y])
    facing = math.cos(math.radians(pose.yaw))
    dangle = _seen(body @ np.array([*legs.dangle, 0])) * pose.legs
    feet, shapes = [], []
    for side in (-1, 1):
        hip = _seen(body @ (np.array(legs.hip) * (1, 1, side))) + moved
        planted = np.array([side * legs.apart, legs.stand])
        foot = (hip + dangle) * (1 - pose.grip) + planted * pose.grip
        feet.append(foot)
        length = math.hypot(*(foot - hip))
        bent = max(0, 1 - length / 24) * 20 + 2
        knee = hip * 0.42 + foot * 0.58 - np.array([facing * bent, 0])
        if pose.legs <= 0.02:
            continue
        shapes += _limb([hip, knee, foot], list(legs.thickness))
        shapes += _limb(
            [
                foot - np.array([legs.toe_back * facing, 0]),
                foot + np.array([legs.toe_front * facing, 0.4]),
            ],
            list(legs.toe_thickness),
        )
    return Legs(feet, shapes)


def outlines(pose: Pose) -> list[Points]:
    """The bird's filled shapes, in units from where the body rests, y down."""
    made = bird()
    body = turned(pose.pitch, pose.roll, pose.yaw)
    moved = np.array([pose.x, -pose.y])

    def placed(points: Points) -> Points:
        return np.asarray(_seen(points) + moved)

    shapes = [_rounded(placed(_wing(made, side, pose) @ body.T)) for side in (-1, 1)]
    shapes += [strip + moved for strip in _tail(made, pose, body)]
    neck_base = body @ np.array([*made.head.neck_base, 0])
    head_at, beak = _head(made, pose, neck_base)
    trunk = np.array([[x, y, 0] for x, y, _ in made.body]) @ body.T
    joints = [*placed(trunk), placed(head_at)]
    radii = [r for _, _, r in made.body] + [made.head.radius]
    shapes += _limb(joints, radii)
    shapes.append(beak + moved)
    shapes += legs_of(made, pose, body).shapes
    return shapes


def length_units() -> float:
    """Beak to tail tip of the bird held level."""
    made = bird()
    still_tail = (0.0,) * TAIL_SEGMENTS
    level = Pose._make([0.0] * 9 + [still_tail] * 2 + [0.0] * 6)
    body = turned(0, 0, 0)
    head_at = _head(made, level, body @ np.array([*made.head.neck_base, 0]))[1]
    tail_tip = made.tail.root[0] - made.tail.segment * len(level.tail_pitch)
    return float(head_at[:, 0].max() - tail_tip)


def on_screen(pose: Pose, place: Place, scene: Affine) -> list[Points]:
    across = -place.pixels_per_unit if place.faces_left_on_arrival else None
    scale = np.array([across or place.pixels_per_unit, place.pixels_per_unit])
    rests = np.array(place.perch) - [0, bird().legs.stand * place.pixels_per_unit]
    matrix = np.array(scene).reshape(2, 3)
    return [
        np.asarray((shape * scale + rests) @ matrix[:, :2].T + matrix[:, 2])
        for shape in outlines(pose)
    ]


def _covered(
    shapes: list[Points], origin: Points, size: tuple[int, int], fine: int
) -> Mask:
    width, height = size
    drawn = np.zeros((height * fine, width * fine), np.uint8)
    for shape in shapes:
        corners = (shape - origin) * fine - 0.5
        exact = np.round(corners * 2**SUBPIXEL_BITS).astype(np.int32)
        cv2.fillPoly(drawn, [exact], 255, cv2.LINE_8, SUBPIXEL_BITS)
    return np.asarray(cv2.resize(drawn, size, interpolation=cv2.INTER_AREA), np.uint8)


def _supersampling(pixels: int) -> int:
    fine = FINEST_SUPERSAMPLING
    while fine > COARSEST_SUPERSAMPLING and pixels * fine**2 > MOST_SUPERSAMPLED_PIXELS:
        fine -= 1
    return fine


def picture(frame: Frame, place: Place, look: Look, size: tuple[int, int]) -> Mask:
    moments = [on_screen(pose, place, frame.scene) for pose in frame.poses]
    everything = np.concatenate([shape for shapes in moments for shape in shapes])
    pad = 3 * look.soft_sigma + 2
    rows, columns = reached(
        (everything.min(0) - pad).tolist(), (everything.max(0) + pad).tolist(), size
    )
    drawn = np.zeros((size[1], size[0]), np.uint8)
    width, height = columns.stop - columns.start, rows.stop - rows.start
    if not width or not height:
        return drawn
    origin = np.array([columns.start, rows.start])
    fine = _supersampling(width * height)
    total = np.zeros((height, width), np.float32)
    for shapes in moments:
        total += _covered(shapes, origin, (width, height), fine)
    mean = total / len(moments)
    if look.soft_sigma > 0:
        mean = np.asarray(
            cv2.GaussianBlur(mean, (0, 0), look.soft_sigma), dtype=np.float32
        )
    drawn[rows, columns] = np.clip(np.rint(mean * look.opacity), 0, 255)
    return drawn


def layer(
    place: Place,
    look: Look,
    frames: list[Frame],
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    def pictures() -> Iterator[bytes]:
        return drawn_once_while_held(
            frames, lambda frame: picture(frame, place, look, size)
        )

    return cached_layer(
        "magpie",
        [bird().model_dump(), place, look, frames, size, fps, VERSION],
        pictures(),
        size,
        fps,
        cache,
    )
