import math
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.framing import Box
from pocketmagpie.layers import cached_layer, drawn_once_while_held
from pocketmagpie.layers import path as drawing
from pocketmagpie.layers.path import Course, Form, Pose

VERSION = 3
# Fine enough for cut-outs, which are 1280 pixels on their long edge, and the same for
# every frame size, so that drafts and finals trace the same outline.
GRID_LINES = 1280
HIDDEN_WITHIN_HEIGHTS = 0.01
SHOWN_BEYOND_HEIGHTS = 0.015
RUN_OFF_HEIGHTS = 0.01
SHORTEST_BIT_HEIGHTS = 0.02
SMALLEST_PIECE_SHARE = 0.02
# Smoothing moves the steps of a cut-out's edge by less than this many grid lines, and
# the corners of a roof by more: seen on the sails of the Sydney Opera House.
CORNER_MOVES = 0.5
CORNER_REACH = 2.5
FOLLOWED_WITHIN_HEIGHTS = 0.1
RECOUNTED_BEYOND_TIMES = 1.5
SAME_EXTREME_HEIGHTS = 2 / GRID_LINES
WALL_DROPS_FOR_EACH_STEP_IN = 4
FEWEST_RING_POINTS = 8
POINTS_COMPARED_AT_ONCE = 512
# Under a pixel at 2160x3840, and it leaves about a tenth of the segments to draw.
SPARED_WITHIN_GRID = 0.3

Begin = Literal["bottom", "top", "left", "right"]
TOWARDS: dict[Begin, tuple[int, int]] = {
    "bottom": (1, 1),
    "top": (1, -1),
    "left": (0, -1),
    "right": (0, 1),
}


class Traced(NamedTuple):
    smooth: float
    holes: bool
    begin: Begin
    skyline: bool


class View(NamedTuple):
    low: np.ndarray
    high: np.ndarray

    def holds(self, points: np.ndarray, margin: float) -> NDArray[np.bool_]:
        inside = (points >= self.low + margin) & (points <= self.high - margin)
        held: NDArray[np.bool_] = inside.all(axis=1)
        return held

    def clipped(self, ring: np.ndarray) -> np.ndarray:
        clipped: np.ndarray = np.clip(ring, self.low, self.high).astype(np.float32)
        return clipped


def view_of(region: Box, size: tuple[int, int]) -> View:
    corner = np.array(region[:2])
    return View(np.maximum(corner, 0), np.minimum(corner + region[2:], size))


def view_past_the_border(region: Box, size: tuple[int, int], run_off: float) -> View:
    low, high = view_of(region, size)
    to_the_edge = HIDDEN_WITHIN_HEIGHTS * size[1]
    off_the_frame = to_the_edge + run_off * size[1]
    return View(
        low - np.where(low <= 0, off_the_frame, to_the_edge),
        high + np.where(high >= size, off_the_frame, to_the_edge),
    )


class Shape(NamedTuple):
    rings: list[np.ndarray]
    middles: np.ndarray


def _grid_size(region: Box, height: int) -> tuple[int, int]:
    across, down = (max(1, round(side / height * GRID_LINES)) for side in region[2:])
    return across, down


def _offset_area(mask: NDArray[np.bool_], offset: float) -> NDArray[np.bool_]:
    reach = offset * GRID_LINES
    if reach > 0:
        away = cv2.distanceTransform(
            (~mask).astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )
        return np.asarray(away - 0.5 <= reach)
    if reach < 0:
        deep = cv2.distanceTransform(
            mask.astype(np.uint8), cv2.DIST_L2, cv2.DIST_MASK_PRECISE
        )
        return np.asarray(0.5 - deep <= reach)
    return mask


def _smoothed_ring(points: np.ndarray, height: int, smooth: float) -> np.ndarray:
    course = drawing.course_of(np.vstack([points, points[:1]]))
    count = max(FEWEST_RING_POINTS, round(course.length * GRID_LINES / height))
    even: np.ndarray = course.at(np.linspace(0, course.length, count, endpoint=False))
    if not smooth:
        return even
    rounded = _blurred_ring(even, smooth * GRID_LINES)
    sharp = _blurred_ring(even, min(1, smooth * GRID_LINES))
    moved = np.linalg.norm(sharp - rounded, axis=1) * GRID_LINES / height
    nearby = _blurred_ring(moved[:, None], CORNER_REACH)
    corner = np.clip(nearby / CORNER_MOVES - 1, 0, 1)
    return np.asarray(rounded + (sharp - rounded) * corner)


def _blurred_ring(ring: np.ndarray, sigma: float) -> np.ndarray:
    reach = math.ceil(3 * sigma)
    weights = np.exp(-0.5 * (np.arange(-reach, reach + 1) / sigma) ** 2)
    weights /= weights.sum()
    wrapped = np.pad(ring, ((reach, reach), (0, 0)), mode="wrap")
    return np.stack(
        [np.convolve(column, weights, "valid") for column in wrapped.T], axis=1
    )


def _carried_past_the_border(mask: NDArray[np.bool_], pad: int) -> NDArray[np.bool_]:
    # The edge pixels are repeated outwards, so that an object cut by the picture's
    # border carries on past it and its outline there falls outside the picture.
    return np.pad(mask, pad, mode="edge")


def _middle_of(rings: list[np.ndarray]) -> np.ndarray:
    moments = [cv2.moments(ring) for ring in rings]
    across, down, area = (
        sum(each[name] for each in moments) for name in ("m10", "m01", "m00")
    )
    return np.array([across / area, down / area])


def _least_movement(middles: np.ndarray, before: np.ndarray) -> np.ndarray:
    moves = middles - before
    least: np.ndarray = moves[np.hypot(*moves.T).argmin()]
    return least


def shape_of(
    matte: NDArray[np.uint8],
    region: Box,
    view: View,
    height: int,
    offset: float,
    traced: Traced,
    run_off: float,
) -> Shape | None:
    grid = _grid_size(region, height)
    mask = np.asarray(cv2.resize(matte, grid, interpolation=cv2.INTER_LINEAR)) > 127
    if not mask.any():
        return None
    scale = np.array(region[2:]) / grid
    corner = np.array(region[:2])
    reach = abs(offset) + 3 * traced.smooth + run_off
    pad = math.ceil(reach * GRID_LINES) + 4
    contours, hierarchy = cv2.findContours(
        _offset_area(_carried_past_the_border(mask, pad), offset).astype(np.uint8),
        cv2.RETR_CCOMP,
        cv2.CHAIN_APPROX_NONE,
    )
    rings = []
    for number, contour in enumerate(contours):
        is_hole = hierarchy[0][number][3] >= 0
        if len(contour) < 3 or (is_hole and not traced.holes):
            continue
        points = corner + (contour[:, 0] - pad + 0.5) * scale
        rings.append(_smoothed_ring(points, height, traced.smooth))
    areas = [float(cv2.contourArea(view.clipped(ring))) for ring in rings]
    largest = max(areas, default=0)
    if largest <= 0:
        return None
    kept = [
        ring
        for ring, area in zip(rings, areas, strict=True)
        if area > 0 and area >= SMALLEST_PIECE_SHARE * largest
    ]
    main = view.clipped(rings[areas.index(largest)])
    everything = [view.clipped(ring) for ring in kept]
    return Shape(kept, np.stack([_middle_of([main]), _middle_of(everything)]))


def _runs(mask: NDArray[np.bool_]) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(mask.astype(np.int8), prepend=0, append=0))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True))


def _without_short_bits(hidden: NDArray[np.bool_]) -> NDArray[np.bool_]:
    if not hidden.any():
        return hidden
    turned = int(hidden.argmax())
    rolled = np.roll(hidden, -turned)
    for start, stop in _runs(~rolled):
        if stop - start < SHORTEST_BIT_HEIGHTS * GRID_LINES:
            rolled[start:stop] = True
    return np.roll(rolled, turned)


class Seen(NamedTuple):
    points: np.ndarray
    hidden: NDArray[np.bool_]

    def hidden_nearest(self, points: np.ndarray) -> NDArray[np.bool_]:
        parts = math.ceil(len(points) / POINTS_COMPARED_AT_ONCE)
        nearest = [
            np.hypot(*(part[:, None] - self.points).T).argmin(axis=0)
            for part in np.array_split(points, parts)
        ]
        hidden: NDArray[np.bool_] = self.hidden[np.concatenate(nearest)]
        return hidden


def _hidden_at_border(
    ring: np.ndarray, view: View, height: int, before: Seen | None
) -> NDArray[np.bool_]:
    hidden = ~view.holds(ring, HIDDEN_WITHIN_HEIGHTS * height)
    between = ~hidden & ~view.holds(ring, SHOWN_BEYOND_HEIGHTS * height)
    if between.any():
        hidden[between] = (
            True if before is None else before.hidden_nearest(ring[between])
        )
    return _without_short_bits(hidden)


def _start_on_side(ring: np.ndarray, begin: Begin, height: int) -> int:
    axis, sign = TOWARDS[begin]
    reach = sign * ring[:, axis]
    furthest = np.flatnonzero(reach >= reach.max() - SAME_EXTREME_HEIGHTS * height)
    across = ring[:, 1 - axis]
    return int(furthest[np.abs(across[furthest] - across.mean()).argmin()])


def _turned_to_go_over_the_top(ring: np.ndarray, begin: Begin) -> np.ndarray:
    goes_left_to_right = cv2.contourArea(ring.astype(np.float32), oriented=True) > 0
    return ring if goes_left_to_right == (begin != "right") else ring[::-1]


def _foot_on_side(ring: np.ndarray, side: Begin) -> int:
    axis, sign = TOWARDS[side]
    outwards, down = sign * ring[:, axis], ring[:, 1]
    return int((WALL_DROPS_FOR_EACH_STEP_IN * outwards + down).argmax())


def _skyline_of(ring: np.ndarray, begin: Begin) -> tuple[int, NDArray[np.bool_]]:
    sides: tuple[Begin, Begin] = (
        ("right", "left") if begin == "right" else ("left", "right")
    )
    first, last = (_foot_on_side(ring, side) for side in sides)
    count = len(ring)
    past_the_end = (np.arange(count) - first) % count > (last - first) % count
    return first, past_the_end


class Track(NamedTuple):
    start: np.ndarray
    length: float
    bends: int
    counted_at: float
    age: int


class Line(NamedTuple):
    course: Course
    stretches: list[tuple[float, float]]
    bends: int


def _spare_free(points: np.ndarray, height: int, closed: bool) -> NDArray[np.bool_]:
    single = points.astype(np.float32)
    tolerance = SPARED_WITHIN_GRID * height / GRID_LINES
    corners = cv2.approxPolyDP(single, tolerance, closed)[:, 0]
    return np.isin(
        single.view(np.complex64)[:, 0],
        np.ascontiguousarray(corners).view(np.complex64),
    )


def _visible_stretches(
    hidden: NDArray[np.bool_], along: np.ndarray
) -> list[tuple[float, float]]:
    shown = ~(hidden | np.roll(hidden, -1))
    return [(float(along[start]), float(along[stop])) for start, stop in _runs(shown)]


def _line_round(
    ring: np.ndarray, start: int, hidden: NDArray[np.bool_], height: int, bends: int
) -> Line:
    turned = np.roll(ring, -start, axis=0)
    closed = np.vstack([turned, turned[:1]])
    steps = np.hypot(*np.diff(closed, axis=0).T)
    along = np.concatenate([[0], np.cumsum(steps)])
    # Chosen on the ring before it is turned, so that what is drawn does not depend
    # on where it started in the frames before.
    kept = np.roll(_spare_free(ring, height, True), -start)
    kept = np.append(kept, True)
    kept[0] = True
    course = Course(closed[kept], along[kept])
    return Line(course, _visible_stretches(np.roll(hidden, -start), along), bends)


class Follower:
    def __init__(
        self,
        begin: Begin,
        view: View,
        height: int,
        bend: float,
        skyline_within: View | None = None,
    ) -> None:
        self.begin: Begin = begin
        self.skyline_within = skyline_within
        self.view = view
        self.height = height
        self.bend = bend
        self.tracks: list[Track] = []
        self.middles = np.zeros((2, 2))
        self.seen: Seen | None = None

    def _continued(
        self, rings: list[np.ndarray], moved: np.ndarray
    ) -> dict[int, tuple[int, Track]]:
        continued: dict[int, tuple[int, Track]] = {}
        oldest_then_longest = sorted(
            self.tracks, key=lambda each: (each.age, each.length), reverse=True
        )
        for track in oldest_then_longest:
            reachable = []
            for number, ring in enumerate(rings):
                if number in continued:
                    continue
                away = np.hypot(*(ring - track.start - moved).T)
                closest = int(away.argmin())
                if away[closest] <= FOLLOWED_WITHIN_HEIGHTS * self.height:
                    reachable.append((float(away[closest]), number, closest))
            if reachable:
                _, number, closest = min(reachable)
                continued[number] = closest, track
        return continued

    def _counted(self, track: Track | None, length: float) -> tuple[int, float]:
        if track and (
            track.counted_at / RECOUNTED_BEYOND_TIMES
            <= length
            <= track.counted_at * RECOUNTED_BEYOND_TIMES
        ):
            return track.bends, track.counted_at
        return max(2, round(length / self.bend)), length

    def lines(self, shape: Shape) -> list[Line]:
        rings = shape.rings
        if self.skyline_within:
            rings = [_turned_to_go_over_the_top(ring, self.begin) for ring in rings]
        continued = self._continued(rings, _least_movement(shape.middles, self.middles))
        lines, tracks, hidden_rings = [], [], []
        for number, ring in enumerate(rings):
            if number in continued:
                start, before = continued[number]
            else:
                start, before = _start_on_side(ring, self.begin, self.height), None
            length = float(np.hypot(*(ring - np.roll(ring, 1, axis=0)).T).sum())
            bends, counted_at = self._counted(before, length)
            hidden = _hidden_at_border(ring, self.view, self.height, self.seen)
            hidden_rings.append(hidden)
            if self.skyline_within:
                in_picture = self.skyline_within.clipped(ring)
                start, below = _skyline_of(in_picture, self.begin)
                hidden = hidden | below
            age = before.age + 1 if before else 0
            tracks.append(Track(ring[start], length, bends, counted_at, age))
            lines.append(_line_round(ring, start, hidden, self.height, bends))
        self.tracks, self.middles = tracks, shape.middles
        self.seen = Seen(np.vstack(rings), np.concatenate(hidden_rings))
        return lines


class Step(NamedTuple):
    frame: int
    offset: float
    pose: Pose


def _part_of_stretch(pose: Pose, before: float, length: float, total: float) -> Pose:
    draw_from, draw_to = (
        min(1.0, max(0.0, (share * total - before) / length))
        for share in (pose.draw_from, pose.draw_to)
    )
    return pose._replace(draw_from=draw_from, draw_to=draw_to)


def _drawn(
    lines: list[Line], form: Form, pose: Pose, size: tuple[int, int], margin: int
) -> np.ndarray:
    canvas = drawing.widened(size, margin)
    drawn = np.zeros(canvas[::-1], np.uint8)
    for line in lines:
        if not line.stretches or not drawing.shows(form, pose):
            continue
        course = line.course
        if form.wobble:
            course = drawing.strayed(course, form, pose, line.bends)
        lengths = [stop - start for start, stop in line.stretches]
        walked = np.cumsum([0, *lengths])
        for (start, stop), (before, after) in zip(
            line.stretches, pairwise(walked.tolist()), strict=True
        ):
            part = _part_of_stretch(pose, before, after - before, float(walked[-1]))
            if not drawing.shows(form, part):
                continue
            points = course.between(start, stop)
            if form.wobble:
                points = points[_spare_free(points, size[1], False)]
            stretch = drawing.course_of(points + margin)
            np.maximum(drawn, drawing.inked(stretch, form, part, canvas), out=drawn)
    return drawn


def layer(
    matte: Callable[[int], NDArray[np.uint8] | None],
    made_from: object,
    region: Box,
    runs_off: bool,
    traced: Traced,
    form: Form,
    steps: list[Step],
    size: tuple[int, int],
    fps: float,
    cache: Path,
    glow: float,
) -> Path:
    height = size[1]
    run_off = RUN_OFF_HEIGHTS + glow / height
    picture = view_of(region, size)
    measured_within, drawn_within = (
        view_past_the_border(region, size, past) if runs_off else picture
        for past in (RUN_OFF_HEIGHTS, run_off)
    )
    follower = Follower(
        traced.begin,
        drawn_within,
        height,
        form.wobble_length,
        picture if traced.skyline else None,
    )

    def draw(step: Step) -> np.ndarray:
        found = matte(step.frame)
        shape = (
            None
            if found is None
            else shape_of(
                found, region, measured_within, height, step.offset, traced, run_off
            )
        )
        if shape is None:
            return np.zeros((height, size[0]), np.uint8)
        lines = follower.lines(shape)

        def line_within(margin: int) -> np.ndarray:
            return _drawn(lines, form, step.pose, size, margin)

        if glow and drawing.shows(form, step.pose):
            return drawing.with_glow(line_within, step.pose.line, size, glow)
        return line_within(0)

    return cached_layer(
        "trace",
        [
            made_from,
            runs_off,
            traced,
            form,
            steps,
            size,
            fps,
            glow,
            VERSION,
            drawing.VERSION,
        ],
        drawn_once_while_held(steps, draw),
        size,
        fps,
        cache,
    )
