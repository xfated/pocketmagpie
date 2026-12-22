import math
from itertools import pairwise
from pathlib import Path
from typing import Literal, NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import cached_gray_layer, drawn_once_while_held

VERSION = 1
SUPERSAMPLING = 4
SUBPIXEL_BITS = 4
SAMPLE_PIXELS = 2.0
FINEST_SAMPLE_PIXELS = 0.5
SAMPLES_A_BEND = 8
ROUND_JOIN_DEGREES = 20
LINES_CLEAR_OF_AN_ARROW_TIP = 1.2
LINE_STOPS_INSIDE_THE_ARROW = 0.8

type Point = tuple[float, float]
Closing = Literal["open", "closed", "filled"]
End = Literal["none", "arrow", "dot", "bar"]


class Form(NamedTuple):
    points: tuple[Point, ...]
    closing: Closing
    smooth: bool
    start: End
    end: End
    head_in_lines: float
    dash: float
    gap: float
    wobble: float
    wobble_length: float
    seed: int


class Pose(NamedTuple):
    shift_x: float
    shift_y: float
    scale: float
    degrees: float
    line: float
    draw_from: float
    draw_to: float
    opacity: float
    wobble_number: int


def without_repeats(points: tuple[Point, ...], closed: bool) -> list[Point]:
    kept = [points[0]]
    kept += [after for before, after in pairwise(points) if after != before]
    if closed and len(kept) > 1 and kept[0] == kept[-1]:
        kept.pop()
    return kept


def _placed(form: Form, pose: Pose) -> np.ndarray:
    points = np.array(without_repeats(form.points, form.closing != "open"))
    given = np.array(form.points)
    middle = (given.min(axis=0) + given.max(axis=0)) / 2
    turn = math.radians(pose.degrees)
    rotation = np.array(
        [[math.cos(turn), -math.sin(turn)], [math.sin(turn), math.cos(turn)]]
    )
    placed: np.ndarray = (points - middle) @ rotation.T * pose.scale
    moved: np.ndarray = placed + middle + (pose.shift_x, pose.shift_y)
    return moved


def _centripetal_piece(
    before: np.ndarray, start: np.ndarray, end: np.ndarray, after: np.ndarray
) -> np.ndarray:
    points = [before, start, end, after]
    knots = [0.0]
    for one, next_one in pairwise(points):
        knots.append(knots[-1] + math.sqrt(math.dist(one, next_one)))
    samples = math.ceil(math.dist(start, end) / SAMPLE_PIXELS) + 1
    at = np.linspace(knots[1], knots[2], samples)[:, None]

    def between(a: np.ndarray, b: np.ndarray, low: int, high: int) -> np.ndarray:
        share = (at - knots[low]) / (knots[high] - knots[low])
        mixed: np.ndarray = a + (b - a) * share
        return mixed

    first = between(points[0], points[1], 0, 1)
    second = between(points[1], points[2], 1, 2)
    third = between(points[2], points[3], 2, 3)
    return between(between(first, second, 0, 2), between(second, third, 1, 3), 1, 2)


def _through(points: np.ndarray, closed: bool, smooth: bool) -> np.ndarray:
    if not smooth:
        return np.vstack([points, points[:1]]) if closed else points
    if closed:
        ringed = np.vstack([points[-1:], points, points[:2]])
    else:
        before, after = 2 * points[0] - points[1], 2 * points[-1] - points[-2]
        ringed = np.vstack([before, points, after])
    pieces = [_centripetal_piece(*ringed[n : n + 4]) for n in range(len(ringed) - 3)]
    return np.vstack([pieces[0], *(piece[1:] for piece in pieces[1:])])


class Course(NamedTuple):
    points: np.ndarray
    along: np.ndarray

    @property
    def length(self) -> float:
        return float(self.along[-1])

    def at(self, distances: np.ndarray | float) -> np.ndarray:
        return np.stack(
            [np.interp(distances, self.along, self.points[:, axis]) for axis in (0, 1)],
            axis=-1,
        )

    def between(self, start: float, stop: float) -> np.ndarray:
        inside = self.points[(self.along > start) & (self.along < stop)]
        return np.vstack([self.at(start), inside, self.at(stop)])


def _course_of(points: np.ndarray) -> Course:
    steps = np.hypot(*np.diff(points, axis=0).T)
    kept = np.concatenate([[True], steps > 0])
    return Course(points[kept], np.concatenate([[0], np.cumsum(steps[steps > 0])]))


def _resampled(course: Course, spacing: float) -> Course:
    even = np.linspace(0, course.length, math.ceil(course.length / spacing) + 1)
    distances = np.union1d(even, course.along)
    return Course(course.at(distances), distances)


def _quadratic_bspline_noise(position: np.ndarray, values: np.ndarray) -> np.ndarray:
    cell = np.floor(position).astype(int)
    share = position - cell
    first, middle, last = (values[(cell + n) % len(values)] for n in range(3))
    mixed: np.ndarray = (
        first * (1 - share) ** 2 / 2
        + middle * (0.5 + share - share**2)
        + last * share**2 / 2
    )
    return mixed


def _wobbled(course: Course, form: Form, pose: Pose) -> Course:
    closed = form.closing != "open"
    bend = form.wobble_length * pose.scale
    spacing = max(FINEST_SAMPLE_PIXELS, min(SAMPLE_PIXELS, bend / SAMPLES_A_BEND))
    fine = _resampled(course, spacing)
    random = np.random.default_rng([form.seed, pose.wobble_number])
    if closed:
        cells = max(2, round(fine.length / bend))
        position = fine.along / fine.length * cells
    else:
        position = fine.along / bend
        cells = int(position[-1]) + 3
    offsets = form.wobble * _quadratic_bspline_noise(
        position, random.uniform(-1, 1, cells)
    )

    def around(distances: np.ndarray) -> np.ndarray:
        return fine.at(distances % fine.length if closed else distances)

    reach = bend / 4
    tangents = around(fine.along + reach) - around(fine.along - reach)
    sizes = np.maximum(np.hypot(*tangents.T), 1e-9)[:, None]
    normals = np.stack([-tangents[:, 1], tangents[:, 0]], axis=1) / sizes
    return _course_of(fine.points + normals * offsets[:, None])


def _drawn_course(form: Form, pose: Pose) -> Course | None:
    closed = form.closing != "open"
    course = _course_of(_through(_placed(form, pose), closed, form.smooth))
    if course.length == 0:
        return None
    return _wobbled(course, form, pose) if form.wobble else course


def _unit(vector: np.ndarray) -> np.ndarray:
    unit: np.ndarray = vector / max(float(np.hypot(*vector)), 1e-9)
    return unit


def _across(direction: np.ndarray) -> np.ndarray:
    return np.array([-direction[1], direction[0]])


def _outwards(course: Course, at: float, back: float, length: float) -> np.ndarray:
    inwards = min(course.length, max(0.0, at + back * length))
    direction = course.at(at) - course.at(inwards)
    if np.hypot(*direction) < 1e-6:
        other = min(course.length, max(0.0, at - back * length))
        direction = course.at(other) - course.at(at)
    return _unit(direction)


class Brush:
    def __init__(self, origin: np.ndarray, size: tuple[int, int]) -> None:
        width, height = size
        self.origin = origin
        self.mask = np.zeros((height * SUPERSAMPLING, width * SUPERSAMPLING), np.uint8)

    def _fixed(self, points: np.ndarray) -> np.ndarray:
        sampled = (points - self.origin) * SUPERSAMPLING - 0.5
        fixed: np.ndarray = np.rint(sampled * 2**SUBPIXEL_BITS).astype(np.int32)
        return fixed

    def polygon(self, points: np.ndarray) -> None:
        cv2.fillConvexPoly(
            self.mask, self._fixed(points), 255, cv2.LINE_8, SUBPIXEL_BITS
        )

    def any_polygon(self, points: np.ndarray) -> None:
        cv2.fillPoly(self.mask, [self._fixed(points)], 255, cv2.LINE_8, SUBPIXEL_BITS)

    # cv2 also fills the pixels on a polygon's edge, which adds one sample to a width.
    def _half(self, width: float) -> float:
        return max(width * SUPERSAMPLING - 1, 0) / 2 / SUPERSAMPLING

    def disc(self, centre: np.ndarray, width: float) -> None:
        radius = self._half(width) * SUPERSAMPLING * 2**SUBPIXEL_BITS
        x, y = self._fixed(centre)
        cv2.circle(
            self.mask,
            (int(x), int(y)),
            round(radius),
            255,
            -1,
            cv2.LINE_8,
            SUBPIXEL_BITS,
        )

    def stroke(self, points: np.ndarray, width: float, round_ends: bool) -> None:
        half = self._half(width)
        steps = np.diff(points, axis=0)
        kept = np.hypot(*steps.T) > 1e-9
        points = np.vstack([points[:1], points[1:][kept]])
        steps = np.diff(points, axis=0)
        if not len(steps):
            return
        directions = steps / np.hypot(*steps.T)[:, None]
        sides = np.stack([-directions[:, 1], directions[:, 0]], axis=1) * half
        for start, stop, side in zip(points[:-1], points[1:], sides, strict=True):
            self.polygon(
                np.array([start + side, stop + side, stop - side, start - side])
            )
        turns = np.sum(directions[:-1] * directions[1:], axis=1)
        sharp = turns < math.cos(math.radians(ROUND_JOIN_DEGREES))
        for joint, before, after, is_sharp in zip(
            points[1:-1], sides[:-1], sides[1:], sharp, strict=True
        ):
            if is_sharp:
                self.disc(joint, width)
                continue
            self.polygon(np.array([joint, joint + before, joint + after]))
            self.polygon(np.array([joint, joint - before, joint - after]))
        if round_ends:
            self.disc(points[0], width)
            self.disc(points[-1], width)

    def shrunk(self) -> np.ndarray:
        height, width = (side // SUPERSAMPLING for side in self.mask.shape)
        return cv2.resize(self.mask, (width, height), interpolation=cv2.INTER_AREA)


def _dashes(start: float, stop: float, dash: float, gap: float) -> list[Point]:
    if not dash or not gap:
        return [(start, stop)]
    period = dash + gap
    spans = (
        (max(start, number * period), min(stop, number * period + dash))
        for number in range(math.floor(start / period), math.ceil(stop / period))
    )
    return [(low, high) for low, high in spans if high > low]


def _head(
    brush: Brush,
    kind: End,
    course: Course,
    at: float,
    back: float,
    line: float,
    size: float,
) -> None:
    tip = course.at(at)
    if kind == "dot":
        brush.disc(tip, size)
        return
    if kind == "arrow":
        direction = _outwards(course, at, back, size)
        base = tip - direction * size
        half = _across(direction) * size / 2
        brush.polygon(np.array([tip, base + half, base - half]))
        return
    direction = _outwards(course, at, back, line)
    half = _across(direction) * size / 2
    thick = direction * line / 2
    brush.polygon(
        np.array(
            [
                tip + half + thick,
                tip - half + thick,
                tip - half - thick,
                tip + half - thick,
            ]
        )
    )


def _stops_short(kind: End, line: float, size: float) -> float:
    if kind != "arrow":
        return 0
    return max(LINE_STOPS_INSIDE_THE_ARROW * size, LINES_CLEAR_OF_AN_ARROW_TIP * line)


def _stroke_the_part(
    brush: Brush, form: Form, course: Course, part: Point, line: float
) -> None:
    start, stop = part
    size = form.head_in_lines * line
    first = start + _stops_short(form.start, line, size)
    last = stop - _stops_short(form.end, line, size)
    if last > first:
        dashed = bool(form.dash and form.gap)
        for low, high in _dashes(first, last, form.dash, form.gap):
            brush.stroke(course.between(low, high), line, round_ends=not dashed)
    for kind, at, back in ((form.start, start, 1), (form.end, stop, -1)):
        if kind != "none":
            _head(brush, kind, course, at, back, line, size)


def _reached(
    course: Course, margin: float, size: tuple[int, int]
) -> tuple[slice, slice]:
    low = np.floor(course.points.min(axis=0) - margin)
    high = np.ceil(course.points.max(axis=0) + margin)
    left, top = (int(each) for each in np.clip(low, 0, size))
    right, bottom = (int(each) for each in np.clip(high, 0, size))
    return slice(top, bottom), slice(left, right)


def alpha(form: Form, pose: Pose, size: tuple[int, int]) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    filled = form.closing == "filled"
    nothing_to_show = (
        pose.opacity <= 0
        or pose.draw_from >= pose.draw_to
        or pose.scale <= 0
        or (not filled and pose.line <= 0)
    )
    course = None if nothing_to_show else _drawn_course(form, pose)
    if course is None:
        return drawn
    line = max(pose.line, 1 / SUPERSAMPLING)
    faded = 1 if filled else min(1, pose.line * SUPERSAMPLING)
    margin = line * (max(form.head_in_lines, 1) + 1) + 2
    rows, columns = _reached(course, margin, size)
    if rows.start >= rows.stop or columns.start >= columns.stop:
        return drawn
    brush = Brush(
        np.array([columns.start, rows.start]),
        (columns.stop - columns.start, rows.stop - rows.start),
    )
    if filled:
        brush.any_polygon(course.points)
    else:
        part = (pose.draw_from * course.length, pose.draw_to * course.length)
        _stroke_the_part(brush, form, course, part, line)
    shown = brush.shrunk() * (pose.opacity * faded)
    drawn[rows, columns] = np.rint(shown).astype(np.uint8)
    return drawn


def layer(
    form: Form, poses: list[Pose], size: tuple[int, int], fps: float, cache: Path
) -> Path:
    return cached_gray_layer(
        "path",
        [form, poses, size, fps, VERSION],
        drawn_once_while_held(poses, lambda pose: alpha(form, pose, size)),
        size,
        fps,
        cache,
    )
