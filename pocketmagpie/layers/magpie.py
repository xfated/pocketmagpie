import math
import re
from collections.abc import Iterator, Sequence
from functools import cache
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import cached_layer, drawn_once_while_held, reached
from pocketmagpie.layers.magpie_motion import Bird, Point, Pose

VERSION = 1
STANDING_HEIGHT_UNITS = 111
SUBPIXEL_BITS = 4
CIRCLE_POINTS = 40
CURVE_POINTS = 16
FINEST_SUPERSAMPLING = 4
MOST_SUPERSAMPLED_PIXELS = 4_000_000
SHADOW_WIDTH_UNITS, SHADOW_HEIGHT_UNITS = 85, 13
SHADOW_BEHIND_UNITS, SHADOW_BELOW_UNITS = 4, 1
SHADOW_SIGMA_UNITS = 3.2
# OpenCV takes colours as blue, green, red.
SHADOW_COLOUR = (20, 14, 12)

Colour = tuple[int, int, int]
Points = NDArray[np.float64]
Affine = tuple[float, float, float, float, float, float]
STILL: Affine = (1, 0, 0, 0, 1, 0)

INK: Colour = (27, 22, 20)
WHITE: Colour = (236, 243, 246)
BLUE: Colour = (168, 99, 42)
BLUE_FAR: Colour = (111, 64, 23)
GREEN: Colour = (96, 112, 21)
GREEN_DARK: Colour = (69, 74, 12)
PUPIL: Colour = (12, 10, 10)


class Part(NamedTuple):
    colour: Colour
    points: Points


class Look(NamedTuple):
    light: Colour
    haze: float
    haze_colour: Colour
    soft_sigma: float
    shadow: float


class Frame(NamedTuple):
    birds: tuple[Bird, ...]
    pixels_per_unit: float
    faces_left: bool
    scene: Affine


def _sampled(start: Points, *controls: Points) -> Points:
    t = np.linspace(0, 1, CURVE_POINTS)[1:, None]
    points = [start, *controls]
    degree = len(controls)
    return np.asarray(
        sum(
            math.comb(degree, n) * t**n * (1 - t) ** (degree - n) * point
            for n, point in enumerate(points)
        )
    )


@cache
def _outline(path: str) -> Points:
    tokens = re.findall(r"[MLCQZ]|-?\d+\.?\d*", path)
    taken = {"M": 1, "L": 1, "Q": 2, "C": 3}
    found = np.zeros((0, 2))
    at, command = 0, "M"
    while at < len(tokens):
        if tokens[at].isalpha():
            command, at = tokens[at], at + 1
            continue
        count = 2 * taken[command]
        given = np.array(tokens[at : at + count], float).reshape(-1, 2)
        at += count
        added = given if taken[command] == 1 else _sampled(found[-1], *given)
        found = np.concatenate([found, added])
    return found


TAIL = "M4 -9 C-20 -10 -60 -8 -98 -5 Q-106 -1 -99 5 C-60 9 -20 10 4 8 Z"
TAIL_SHADE = "M0 0 C-30 -1 -66 0 -100 0 Q-103 4 -98 5 C-60 9 -20 10 4 8 Z"
BELLY = "M-36 -10 C-20 -26 26 -28 38 -8 C40 14 16 27 -6 25 C-26 23 -40 8 -36 -10 Z"
MANTLE = "M34 -26 C10 -34 -22 -26 -46 -8 C-48 0 -44 6 -38 6 C-26 -6 0 -6 30 2 Z"
RUMP = "M-34 -2 C-34 14 -26 22 -18 23 C-28 24 -44 14 -46 -2 Z"
FOLDED_WING = "M20 -12 C2 -17 -24 -12 -56 3 C-40 12 -8 14 8 7 C16 3 21 -4 20 -12 Z"
FOLDED_BLUE = "M6 3 C-10 -1 -30 0 -54 3.4 C-38 11 -8 13 6 8 C10 6 10 4 6 3 Z"
SHOULDER = "M24 -17 C10 -22 -10 -18 -22 -9 C-8 -6 14 -4 22 -8 C25 -11 26 -14 24 -17 Z"
UPPER_BEAK = "M10 -10 C22 -8 32 -4 40 2.5 L12 4 Z"
LOWER_BEAK = "M0 -3 L27 0.5 C18 5 8 8 -2 8 Z"


def _turned(points: Points, degrees: float) -> Points:
    turn = math.radians(degrees)
    cos, sin = math.cos(turn), math.sin(turn)
    return np.asarray(points @ np.array([[cos, sin], [-sin, cos]]))


def _circle(x: float, y: float, radius: float) -> Points:
    angles = np.linspace(0, math.tau, CIRCLE_POINTS, endpoint=False)
    return np.stack([np.cos(angles), np.sin(angles)], axis=1) * radius + (x, y)


def _hull(*circles: tuple[float, float, float]) -> Points:
    points = np.concatenate([_circle(*circle) for circle in circles])
    hull = cv2.convexHull(points.astype(np.float32))
    return np.asarray(hull, np.float64).reshape(-1, 2)


def _stroke(colour: Colour, width: float, start: Point, end: Point) -> Part:
    return Part(colour, _hull((*start, width / 2), (*end, width / 2)))


def _leg(hip: Point, foot: Point, tuck: float, thigh_width: float) -> Iterator[Part]:
    hip_x, hip_y = hip
    foot_x, foot_y = foot
    if tuck > 0.02:
        foot_x += (hip_x - 26 - foot_x) * tuck
        foot_y += (hip_y + 8 - foot_y) * tuck
    thigh, shin = 19, 32
    across, down = foot_x - hip_x, foot_y - 3 - hip_y
    reach = min(max(math.hypot(across, down), 8), thigh + shin - 0.1)
    bend = math.acos((thigh**2 + reach**2 - shin**2) / (2 * thigh * reach))
    angle = math.atan2(down, across) + bend
    knee = (hip_x + thigh * math.cos(angle), hip_y + thigh * math.sin(angle))
    ankle = (foot_x, foot_y - 3)
    yield _stroke(INK, thigh_width, hip, knee)
    yield _stroke(INK, 3.6, knee, ankle)
    spread = 0.4 + 0.6 * (1 - tuck)
    for toe_x, toe_y in ((13, 2), (7, 3), (-8, 2)):
        tip = (foot_x + toe_x * spread, foot_y - 3 + toe_y * (1 - tuck))
        yield _stroke(INK, 3, ankle, tip)


def _spread_wing(open_: float, flap: float, far: bool) -> Iterator[Part]:
    origin = np.array((18, -17) if far else (12, -13), float)
    beat = flap if abs(flap) > 0.12 else math.copysign(0.12, flap)
    length = 104 * open_ * (0.35 + 0.65 * abs(beat))
    side = -1 if beat > 0 else 1
    sweep = -22 - 26 * (1 - abs(beat))

    def at(out: float, back: float) -> Points:
        x = -46 * back * (1 - 0.25 * out) + sweep * out
        return np.array((x, side * length * out))

    def shape(colour: Colour, start: Points, *segments: tuple[Points, ...]) -> Part:
        points = start[None]
        for segment in segments:
            added = segment[0][None]
            if len(segment) > 1:
                added = _sampled(points[-1], *segment)
            points = np.concatenate([points, added])
        return Part(colour, points + origin)

    trailing = (at(0.25, 1.35), at(0, 1.15))
    yield shape(
        INK,
        at(0, -0.25),
        (at(0.3, -0.42), at(0.56, -0.22)),
        (at(0.6, 1.0),),
        trailing,
    )
    yield shape(
        BLUE_FAR if far else BLUE,
        at(0.05, 0.55),
        (at(0.57, 0.5),),
        (at(0.6, 1.0),),
        trailing,
    )
    feathers = 6
    for number in range(feathers):
        place = number / (feathers - 1)
        out, front, back = 1.04 - 0.34 * place, -0.22 + 0.92 * place, -0.1 + 1.5 * place
        middle, along = (0.5 + out) / 2, (front + back) / 2
        yield shape(
            INK,
            at(0.5, front),
            (at(middle, along - 0.12), at(out, back)),
            (at(middle, along + 0.34), at(0.5, front + 0.34)),
        )
    for number in range(feathers):
        place = number / (feathers - 1)
        out, front, back = (
            0.92 - 0.3 * place,
            -0.12 + 0.88 * place,
            -0.06 + 1.42 * place,
        )
        middle, along = (0.56 + out) / 2, (front + back) / 2
        yield shape(
            WHITE,
            at(0.56, front),
            (at(middle, along - 0.02), at(out, back)),
            (at(middle, along + 0.22), at(0.56, front + 0.2)),
        )


def parts(pose: Pose) -> list[Part]:
    hips = np.array((0.0, -(50 + pose.lift)))

    def on_body(colour: Colour, points: Points) -> Part:
        return Part(colour, _turned(points, -pose.lean) + hips)

    def body(found: Iterator[Part]) -> Iterator[Part]:
        return (on_body(part.colour, part.points) for part in found)

    def hip(along: float) -> Point:
        x, y = _turned(np.array((-6 + along, 14.0)), -pose.lean) + hips
        return float(x), float(y)

    spread = pose.wing > 0.02
    found: list[Part] = []
    if spread:
        found += body(_spread_wing(pose.wing, pose.flap * 0.92 + 0.06, True))
    for colour, path in ((GREEN, TAIL), (GREEN_DARK, TAIL_SHADE)):
        found.append(on_body(colour, _turned(_outline(path), pose.tail) + (-40, -3)))
    found += _leg(hip(5), pose.feet[1], pose.tuck, 6)
    for colour, path in ((WHITE, BELLY), (INK, RUMP), (INK, MANTLE)):
        found.append(on_body(colour, _outline(path)))
    head_x, head_y = 38 + 13 * pose.neck, -28 + 8 * pose.neck
    found.append(on_body(INK, _hull((25, -10, 17.5), (head_x, head_y, 17))))
    found.append(on_body(INK, _hull((8, -17, 9), (25, -14, 16))))
    found += _leg(hip(0), pose.feet[0], pose.tuck, 7)
    if spread:
        found.append(on_body(WHITE, _outline(SHOULDER)))
        found += body(_spread_wing(pose.wing, pose.flap, False))
    else:
        for colour, path in (
            (INK, FOLDED_WING),
            (BLUE, FOLDED_BLUE),
            (WHITE, SHOULDER),
        ):
            found.append(on_body(colour, _outline(path)))
    neck = _turned(np.array((head_x, head_y)), -pose.lean) + hips

    def on_head(colour: Colour, points: Points) -> Part:
        return Part(colour, _turned(points, pose.head) + neck)

    found.append(on_head(INK, _outline(UPPER_BEAK)))
    lower = _turned(_outline(LOWER_BEAK), pose.beak * 22) + (10, 3)
    found.append(on_head(INK, lower))
    found.append(on_head(INK, _circle(0, 0, 17)))
    if pose.blink > 0.5:
        lid = _stroke(WHITE, 1.8, (2, -4), (9, -4))
        found.append(on_head(WHITE, lid.points))
    else:
        found.append(on_head(WHITE, _circle(5.5, -4, 4.1)))
        found.append(on_head(PUPIL, _circle(6.4, -4, 2.6)))
    return found


def _placed(points: Points, bird: Bird, frame: Frame) -> Points:
    across = -frame.pixels_per_unit if frame.faces_left else frame.pixels_per_unit
    placed = points * (across, frame.pixels_per_unit) + (bird.x, bird.y)
    scene = np.array(frame.scene).reshape(2, 3)
    return np.asarray(placed @ scene[:, :2].T + scene[:, 2])


def _lit(colour: Colour, look: Look) -> Colour:
    blue, green, red = (
        round(own * light / 255 * (1 - look.haze) + far * look.haze)
        for own, light, far in zip(colour, look.light, look.haze_colour, strict=True)
    )
    return blue, green, red


def _fill(
    drawn: NDArray[np.uint8],
    colour: tuple[int, ...],
    points: Points,
    origin: Point,
    fine: int,
) -> None:
    corners = (points - origin) * fine - 0.5
    exact = np.round(corners * 2**SUBPIXEL_BITS).astype(np.int32)
    cv2.fillPoly(drawn, [exact], colour, cv2.LINE_8, SUBPIXEL_BITS)


def _premultiplied(
    placed: Sequence[Part], origin: Point, size: tuple[int, int]
) -> NDArray[np.float32]:
    width, height = size
    fine = FINEST_SUPERSAMPLING
    while fine > 1 and width * height * fine**2 > MOST_SUPERSAMPLED_PIXELS:
        fine -= 1
    drawn = np.zeros((height * fine, width * fine, 4), np.uint8)
    for colour, points in placed:
        _fill(drawn, (*colour, 255), points, origin, fine)
    small = cv2.resize(drawn, size, interpolation=cv2.INTER_AREA)
    return small.astype(np.float32)


def _shadow(bird: Bird, frame: Frame, look: Look) -> tuple[Points, float] | None:
    strength = look.shadow * bird.on_the_ground
    if strength <= 0:
        return None
    ellipse = _circle(0, 0, 1) * (SHADOW_WIDTH_UNITS / 2, SHADOW_HEIGHT_UNITS / 2)
    ellipse += (-SHADOW_BEHIND_UNITS, SHADOW_BELOW_UNITS)
    return _placed(ellipse, bird, frame), strength


def _blurred(picture: NDArray[np.float32], sigma: float) -> NDArray[np.float32]:
    if sigma <= 0:
        return picture
    return np.asarray(cv2.GaussianBlur(picture, (0, 0), sigma), np.float32)


def picture(frame: Frame, look: Look, size: tuple[int, int]) -> NDArray[np.uint8]:
    # ffmpeg's overlay takes straight alpha, and averaging and blurring need it multiplied in.
    drawn = np.zeros((size[1], size[0], 4), np.uint8)
    birds = [
        [
            Part(_lit(part.colour, look), _placed(part.points, bird, frame))
            for part in parts(bird.pose)
        ]
        for bird in frame.birds
    ]
    shadow = _shadow(frame.birds[0], frame, look)
    points = [part.points for placed in birds for part in placed]
    shadow_sigma = SHADOW_SIGMA_UNITS * frame.pixels_per_unit
    pad = 3 * look.soft_sigma + 2
    if shadow:
        points.append(shadow[0])
        pad += 3 * shadow_sigma
    everything = np.concatenate(points)
    rows, columns = reached(
        (everything.min(0) - pad).tolist(), (everything.max(0) + pad).tolist(), size
    )
    width, height = columns.stop - columns.start, rows.stop - rows.start
    if not width or not height:
        return drawn
    origin = (columns.start, rows.start)
    total = sum(
        (_premultiplied(placed, origin, (width, height)) for placed in birds),
        start=np.zeros((height, width, 4), np.float32),
    )
    seen = _blurred(np.asarray(total / len(birds), np.float32), look.soft_sigma)
    if shadow:
        flat = np.zeros((height, width), np.uint8)
        _fill(flat, (255,), shadow[0], origin, 1)
        under = _blurred(flat.astype(np.float32), shadow_sigma) * shadow[1]
        under = under * (1 - seen[..., 3] / 255)
        seen[..., :3] += under[..., None] * np.array(SHADOW_COLOUR, np.float32) / 255
        seen[..., 3] += under
    alpha = seen[..., 3:]
    colour = seen[..., :3] * 255 / np.maximum(alpha, 1e-6)
    straight = np.concatenate([np.where(alpha > 0.5, colour, 0), alpha], axis=2)
    drawn[rows, columns] = np.clip(np.rint(straight), 0, 255).astype(np.uint8)
    return drawn


def layer(
    look: Look, frames: list[Frame], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    return cached_layer(
        "magpie",
        [look, frames, size, fps, VERSION],
        drawn_once_while_held(frames, lambda frame: picture(frame, look, size)),
        size,
        fps,
        cache,
        "bgra",
    )
