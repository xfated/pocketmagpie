import math
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Literal, NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import (
    SUBPIXEL_BITS,
    cached_layer,
    drawn_once_while_held,
    reached,
)

VERSION = 1
SUPERSAMPLING = 4
SAMPLE_PIXELS = 2.0
FINEST_SAMPLE_PIXELS = 0.5
SAMPLES_A_BEND = 8
BEND_COUNT_SPACING_HEIGHTS = 0.001
BEND_COUNT_DIGITS = 2
UNNOTICED_WIDTH_ERROR = 0.02
# cv2's fill of a slanted line is up to 40% off at 1 sample wide, and on widths of
# 0.0005 to 0.006 of the height within 10% from 8 even samples on.
FEWEST_SAMPLES = 8
SOLID = 255
ROUND_JOIN_DEGREES = 20
LINES_CLEAR_OF_AN_ARROW_TIP = 1.2
LINE_STOPS_INSIDE_THE_ARROW = 0.8
GLOW_BESIDE_THE_LINE = 0.6
GLOW_SIGMAS = 3
GLOW_SHRINK = 4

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

    @property
    def closed(self) -> bool:
        return self.closing != "open"


class Finish(NamedTuple):
    taper: float = 0
    glow: float = 0


PLAIN = Finish()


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


def _without_repeats(points: tuple[Point, ...], closed: bool) -> list[Point]:
    kept = [points[0]]
    kept += [after for before, after in pairwise(points) if after != before]
    if closed and len(kept) > 1 and kept[0] == kept[-1]:
        kept.pop()
    return kept


def _placed(form: Form, pose: Pose) -> np.ndarray:
    points = np.array(_without_repeats(form.points, form.closed))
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
    spacing: float,
    before: np.ndarray,
    start: np.ndarray,
    end: np.ndarray,
    after: np.ndarray,
) -> np.ndarray:
    points = [before, start, end, after]
    knots = [0.0]
    for one, next_one in pairwise(points):
        knots.append(knots[-1] + math.sqrt(math.dist(one, next_one)))
    samples = math.ceil(math.dist(start, end) / spacing) + 1
    at = np.linspace(knots[1], knots[2], samples)[:, None]

    def between(a: np.ndarray, b: np.ndarray, low: int, high: int) -> np.ndarray:
        share = (at - knots[low]) / (knots[high] - knots[low])
        mixed: np.ndarray = a + (b - a) * share
        return mixed

    first = between(points[0], points[1], 0, 1)
    second = between(points[1], points[2], 1, 2)
    third = between(points[2], points[3], 2, 3)
    return between(between(first, second, 0, 2), between(second, third, 1, 3), 1, 2)


def _through(
    points: np.ndarray, closed: bool, smooth: bool, spacing: float = SAMPLE_PIXELS
) -> np.ndarray:
    if not smooth:
        return np.vstack([points, points[:1]]) if closed else points
    if closed:
        ringed = np.vstack([points[-1:], points, points[:2]])
    else:
        before, after = 2 * points[0] - points[1], 2 * points[-1] - points[-2]
        ringed = np.vstack([before, points, after])
    pieces = [
        _centripetal_piece(spacing, *ringed[n : n + 4]) for n in range(len(ringed) - 3)
    ]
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
        first = np.searchsorted(self.along, start, "right")
        inside = self.points[first : np.searchsorted(self.along, stop, "left")]
        return np.vstack([self.at(start), inside, self.at(stop)])


def course_of(points: np.ndarray) -> Course:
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


def bends_round(form: Form, height: int) -> int:
    points = np.array(_without_repeats(form.points, closed=True)) / height
    flat = _through(points, True, form.smooth, BEND_COUNT_SPACING_HEIGHTS)
    bends = course_of(flat).length / (form.wobble_length / height)
    return max(2, round(round(bends, BEND_COUNT_DIGITS)))


def strayed(course: Course, form: Form, pose: Pose, bends: int | None) -> Course:
    bend = form.wobble_length * pose.scale
    spacing = max(FINEST_SAMPLE_PIXELS, min(SAMPLE_PIXELS, bend / SAMPLES_A_BEND))
    fine = _resampled(course, spacing)
    random = np.random.default_rng([form.seed, pose.wobble_number])
    if bends is None:
        position = fine.along / bend
        cells = int(position[-1]) + 3
    else:
        position = fine.along / fine.length * bends
        cells = bends if form.closed else bends + 3
    amplitude = form.wobble * min(1, pose.scale)
    offsets = amplitude * _quadratic_bspline_noise(
        position, random.uniform(-1, 1, cells)
    )

    def around(distances: np.ndarray) -> np.ndarray:
        return fine.at(distances % fine.length if form.closed else distances)

    reach = bend / 4
    tangents = around(fine.along + reach) - around(fine.along - reach)
    sizes = np.maximum(np.hypot(*tangents.T), 1e-9)[:, None]
    normals = np.stack([-tangents[:, 1], tangents[:, 0]], axis=1) / sizes
    return Course(fine.points + normals * offsets[:, None], fine.along)


def wobbled(course: Course, form: Form, pose: Pose, bends: int | None) -> Course:
    return course_of(strayed(course, form, pose, bends).points)


def _drawn_course(form: Form, pose: Pose, height: int) -> Course | None:
    course = course_of(_through(_placed(form, pose), form.closed, form.smooth))
    if course.length == 0:
        return None
    if not form.wobble:
        return course
    bends = bends_round(form, height) if form.closed else None
    return wobbled(course, form, pose, bends)


def _unit(vector: np.ndarray) -> np.ndarray:
    unit: np.ndarray = vector / max(float(np.hypot(*vector)), 1e-9)
    return unit


def _across(direction: np.ndarray) -> np.ndarray:
    return np.array([-direction[1], direction[0]])


def _where_it_leaves(
    course: Course, at: float, back: float, radius: float
) -> tuple[np.ndarray, float]:
    walk = (
        course.between(at, course.length) if back > 0 else course.between(0, at)[::-1]
    )
    tip = walk[0]
    away = np.hypot(*(walk - tip).T)
    steps = np.hypot(*np.diff(walk, axis=0).T)
    walked = np.concatenate([[0], np.cumsum(steps)])
    outside = np.flatnonzero(away >= radius)
    if not len(outside):
        farthest = int(away.argmax())
        return walk[farthest], math.inf
    first = int(outside[0])
    inner, step = walk[first - 1], walk[first] - walk[first - 1]
    offset = inner - tip
    a, b, c = step @ step, 2 * offset @ step, offset @ offset - radius**2
    share = (-b + math.sqrt(max(b**2 - 4 * a * c, 0))) / (2 * a)
    return inner + step * share, float(walked[first - 1] + steps[first - 1] * share)


def _outwards(course: Course, at: float, back: float, radius: float) -> np.ndarray:
    tip = course.at(at)
    direction = tip - _where_it_leaves(course, at, back, radius)[0]
    if np.hypot(*direction) < 1e-6:
        direction = _where_it_leaves(course, at, -back, radius)[0] - tip
    return _unit(direction)


def _whole_samples(width: float) -> tuple[int, int]:
    wanted = width * SUPERSAMPLING
    nearest = round(wanted)
    if nearest >= FEWEST_SAMPLES and abs(nearest - wanted) <= (
        UNNOTICED_WIDTH_ERROR * wanted
    ):
        return nearest, SOLID
    drawn = max(FEWEST_SAMPLES, 2 * math.ceil(wanted / 2))
    return drawn, max(1, round(SOLID * wanted / drawn))


class Brush:
    def __init__(self, origin: np.ndarray, size: tuple[int, int]) -> None:
        width, height = size
        self.origin = origin
        self.far_corner = origin + size
        self.mask = np.zeros((height * SUPERSAMPLING, width * SUPERSAMPLING), np.uint8)

    def _fixed(self, points: np.ndarray) -> np.ndarray:
        sampled = (points - self.origin) * SUPERSAMPLING - 0.5
        fixed: np.ndarray = np.rint(sampled * 2**SUBPIXEL_BITS).astype(np.int32)
        return fixed

    def near(self, points: np.ndarray, margin: float) -> np.ndarray:
        low = np.minimum(points[:-1], points[1:]) - margin
        high = np.maximum(points[:-1], points[1:]) + margin
        near: np.ndarray = np.all(
            (low <= self.far_corner) & (high >= self.origin), axis=1
        )
        return near

    def polygon(self, points: np.ndarray, ink: int = SOLID) -> None:
        cv2.fillConvexPoly(
            self.mask, self._fixed(points), ink, cv2.LINE_8, SUBPIXEL_BITS
        )

    def any_polygon(self, points: np.ndarray) -> None:
        cv2.fillPoly(self.mask, [self._fixed(points)], SOLID, cv2.LINE_8, SUBPIXEL_BITS)

    def _dot(self, centre: np.ndarray, samples: float, ink: int) -> None:
        # cv2 also fills the pixels on an edge, which adds one sample to a width.
        radius = max(samples - 1, 0) / 2 * 2**SUBPIXEL_BITS
        x, y = self._fixed(centre)
        cv2.circle(
            self.mask,
            (int(x), int(y)),
            round(radius),
            ink,
            -1,
            cv2.LINE_8,
            SUBPIXEL_BITS,
        )

    def disc(self, centre: np.ndarray, width: float, ink: int = SOLID) -> None:
        self._dot(centre, width * SUPERSAMPLING, ink)

    def stroke(self, points: np.ndarray, width: float, round_ends: bool) -> None:
        points = course_of(points).points
        if len(points) < 2:
            return
        samples, ink = _whole_samples(width)
        steps = np.diff(points, axis=0)
        directions = steps / np.hypot(*steps.T)[:, None]
        # The edge pixels cv2 adds are this much of a sample, measured across a slant.
        edge = np.abs(directions).max(axis=1)
        normals = np.stack([-directions[:, 1], directions[:, 0]], axis=1)
        sides = normals * ((samples - edge) / 2 / SUPERSAMPLING)[:, None]
        near = self.near(points, width)
        for n in np.flatnonzero(near):
            start, stop, side = points[n], points[n + 1], sides[n]
            self.polygon(
                np.array([start + side, stop + side, stop - side, start - side]), ink
            )
        turns = np.sum(directions[:-1] * directions[1:], axis=1)
        sharp = turns < math.cos(math.radians(ROUND_JOIN_DEGREES))
        for n in np.flatnonzero(near[:-1] | near[1:]):
            joint = points[n + 1]
            if sharp[n]:
                self._dot(joint, samples, ink)
                continue
            for way in (1, -1):
                wedge = [joint, joint + way * sides[n], joint + way * sides[n + 1]]
                self.polygon(np.array(wedge), ink)
        if round_ends:
            self._dot(points[0], samples, ink)
            self._dot(points[-1], samples, ink)

    def shrunk(self) -> np.ndarray:
        height, width = (side // SUPERSAMPLING for side in self.mask.shape)
        return cv2.resize(self.mask, (width, height), interpolation=cv2.INTER_AREA)


def _dashes(start: float, stop: float, dash: float, gap: float) -> list[Point]:
    period = dash + gap
    spans = (
        (max(start, number * period), min(stop, number * period + dash))
        for number in range(math.floor(start / period), math.ceil(stop / period))
    )
    trim = 0.5 / SUPERSAMPLING
    return [(low + trim, high - trim) for low, high in spans if high - low > 2 * trim]


def _stretches_in_reach(
    brush: Brush, course: Course, start: float, stop: float, margin: float
) -> list[Point]:
    near = brush.near(course.points, margin).astype(np.int8)
    edges = np.flatnonzero(np.diff(near, prepend=0, append=0))
    stretches = (
        (max(start, course.along[first]), min(stop, course.along[last]))
        for first, last in zip(edges[::2], edges[1::2], strict=True)
    )
    return [(float(low), float(high)) for low, high in stretches if high > low]


def _head(
    brush: Brush,
    kind: End,
    course: Course,
    at: float,
    back: float,
    line: float,
    size: float,
    ink: int,
) -> None:
    tip = course.at(at)
    if kind == "dot":
        brush.disc(tip, size, ink)
        return
    if kind == "arrow":
        direction = _outwards(course, at, back, size)
        base = tip - direction * size
        half = _across(direction) * size / 2
        brush.polygon(np.array([tip, base + half, base - half]), ink)
        return
    half = _across(_outwards(course, at, back, line)) * size / 2
    brush.stroke(np.array([tip + half, tip - half]), line, round_ends=False)


def _stops_short(
    kind: End, course: Course, at: float, back: float, line: float, size: float
) -> float:
    if kind != "arrow":
        return 0
    inside = max(LINE_STOPS_INSIDE_THE_ARROW * size, LINES_CLEAR_OF_AN_ARROW_TIP * line)
    return _where_it_leaves(course, at, back, inside)[1]


def _stroke_tapered(
    brush: Brush,
    course: Course,
    trimmed: Point,
    part: Point,
    line: float,
    taper: float,
) -> None:
    first, last = trimmed
    start, stop = part
    bends = np.clip(course.along, first, last)
    cuts = np.union1d(np.arange(first, last, SAMPLE_PIXELS), bends)
    for low, high in pairwise(cuts):
        towards_the_start = (stop - (low + high) / 2) / (stop - start)
        width = line * (1 - taper * towards_the_start)
        brush.stroke(course.at(np.array([low, high])), width, round_ends=True)


def _stroke_the_part(
    brush: Brush,
    form: Form,
    course: Course,
    part: Point,
    line: float,
    taper: float,
) -> None:
    start, stop = part
    thinnest = 1 / SUPERSAMPLING
    head_line = max(line, thinnest)
    size = form.head_in_lines * head_line
    first = start + _stops_short(form.start, course, start, 1, head_line, size)
    last = stop - _stops_short(form.end, course, stop, -1, head_line, size)
    if last > first and taper:
        _stroke_tapered(brush, course, (first, last), part, line, taper)
    elif last > first and not form.dash:
        brush.stroke(course.between(first, last), line, round_ends=True)
    elif last > first:
        for near_from, near_to in _stretches_in_reach(brush, course, first, last, line):
            for low, high in _dashes(near_from, near_to, form.dash, form.gap):
                brush.stroke(course.between(low, high), line, round_ends=False)
    ink = max(1, round(SOLID * min(1, line / thinnest)))
    for kind, at, back in ((form.start, start, 1), (form.end, stop, -1)):
        if kind != "none":
            _head(brush, kind, course, at, back, head_line, size, ink)


def shows(form: Form, pose: Pose) -> bool:
    filled = form.closing == "filled"
    return not (
        pose.opacity <= 0
        or pose.draw_from >= pose.draw_to
        or pose.scale <= 0
        or (not filled and pose.line <= 0)
    )


def inked(
    course: Course,
    form: Form,
    pose: Pose,
    size: tuple[int, int],
    taper: float = 0,
) -> np.ndarray:
    width, height = size
    drawn = np.zeros((height, width), np.uint8)
    margin = max(pose.line, 1 / SUPERSAMPLING) * (form.head_in_lines + 1) + 2
    rows, columns = reached(
        (course.points.min(axis=0) - margin).tolist(),
        (course.points.max(axis=0) + margin).tolist(),
        size,
    )
    if rows.start == rows.stop or columns.start == columns.stop:
        return drawn
    brush = Brush(
        np.array([columns.start, rows.start]),
        (columns.stop - columns.start, rows.stop - rows.start),
    )
    if form.closing == "filled":
        brush.any_polygon(course.points)
    else:
        part = (pose.draw_from * course.length, pose.draw_to * course.length)
        _stroke_the_part(brush, form, course, part, pose.line, taper)
    drawn[rows, columns] = np.rint(brush.shrunk() * pose.opacity).astype(np.uint8)
    return drawn


def _halo(core: np.ndarray, line: float, reach: float) -> np.ndarray:
    sigma = reach / GLOW_SIGMAS
    height, width = core.shape
    small = cv2.resize(
        core.astype(np.float32),
        (math.ceil(width / GLOW_SHRINK), math.ceil(height / GLOW_SHRINK)),
        interpolation=cv2.INTER_AREA,
    )
    kernel = 2 * math.ceil(reach / GLOW_SHRINK) + 1
    blurred = cv2.GaussianBlur(
        small, (kernel, kernel), sigma / GLOW_SHRINK, borderType=cv2.BORDER_CONSTANT
    )
    peak_beside_a_long_line = math.erf(line / (2 * math.sqrt(2) * sigma))
    gain = GLOW_BESIDE_THE_LINE / peak_beside_a_long_line
    grown = cv2.resize(blurred, (width, height), interpolation=cv2.INTER_LINEAR)
    return np.asarray(np.minimum(grown * gain / SOLID, 1))


def widened(size: tuple[int, int], margin: int) -> tuple[int, int]:
    return size[0] + 2 * margin, size[1] + 2 * margin


def with_glow(
    core_within: Callable[[int], np.ndarray],
    line: float,
    size: tuple[int, int],
    glow: float,
) -> np.ndarray:
    width, height = size
    margin = GLOW_SHRINK * math.ceil(glow / GLOW_SHRINK)
    core = core_within(margin)
    unlit = (1 - core / SOLID) * (1 - _halo(core, line, glow))
    lit = np.rint(SOLID * (1 - unlit)).astype(np.uint8)
    return np.asarray(lit[margin : margin + height, margin : margin + width])


def _glowing(
    course: Course,
    form: Form,
    pose: Pose,
    size: tuple[int, int],
    finish: Finish,
) -> np.ndarray:
    def core_within(margin: int) -> np.ndarray:
        moved = Course(course.points + margin, course.along)
        return inked(moved, form, pose, widened(size, margin), finish.taper)

    line = math.inf if form.closing == "filled" else pose.line
    return with_glow(core_within, line, size, finish.glow)


def alpha(
    form: Form, pose: Pose, size: tuple[int, int], finish: Finish = PLAIN
) -> np.ndarray:
    width, height = size
    course = _drawn_course(form, pose, height) if shows(form, pose) else None
    if course is None:
        return np.zeros((height, width), np.uint8)
    if finish.glow:
        return _glowing(course, form, pose, size, finish)
    return inked(course, form, pose, size, finish.taper)


def layer(
    form: Form,
    poses: list[Pose],
    size: tuple[int, int],
    fps: float,
    cache: Path,
    finish: Finish = PLAIN,
) -> Path:
    return cached_layer(
        "path",
        [form, poses, size, fps, VERSION, *([finish] if finish != PLAIN else [])],
        drawn_once_while_held(poses, lambda pose: alpha(form, pose, size, finish)),
        size,
        fps,
        cache,
    )
