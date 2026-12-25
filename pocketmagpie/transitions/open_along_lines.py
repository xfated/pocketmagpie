import math
from pathlib import Path
from typing import Annotated, NamedTuple

import cv2
import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.layers import areas_between_lines as between
from pocketmagpie.layers import line_snapping, smooth
from pocketmagpie.layers.planes import MARGIN_CELLS, Grid, Plane
from pocketmagpie.layers.warp import Look, Picture, warped
from pocketmagpie.state import Seconds, UserError
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import Window, transition

NAME = "open_along_lines"
FLIGHT_SECONDS_AT_LEAST = 0.25
MOST_ZOOM = 30.0
ZOOM_WHEN_NOTHING_STAYS = 3.0
GENTLE_TURN, ROUNDING_PASSES = math.radians(50), 3
ROWS_TO_MEASURE_ON = 320
PAST_THE_EDGE = 0.05

# Picked by eye on 720x1280 footage of cloth seams.
EDGE_SOFT_OF_HEIGHT = 0.0012
OPENING_FRONT_SOFT_OF_HEIGHT = 0.09
LIGHT_FRONT_SOFT_OF_HEIGHT = 0.02
BRIGHT_FRONT_OF_HEIGHT = 0.05
GLOW_REACH_OF_HEIGHT = 0.055
GLOW_NEAR_OF_HEIGHT, GLOW_FAR_OF_HEIGHT = 0.008, 0.026
CENTRE_GLOW_OF_HEIGHT = 0.055
OUTLINE_WIDER_THAN_LINES = 1.6
DISC_WITHOUT_OPENING_OF_HEIGHT = 0.035
HALO_REACH_OF_HEIGHT = 0.085
HALO_STRENGTH = 0.85
FLARE_REACH_OF_HEIGHT = 0.62
BLOOM_SPREAD_OF_HEIGHT, BLOOM_STRENGTH = 0.04, 1.5
FLIGHT_SOFT_OF_HEIGHT = 0.0018
STAYS_SOFT_IN_FLIGHT_OF_HEIGHT = 0.008
MELTING_EDGE_REACH_OF_HEIGHT = 0.09
LIGHT_FADES_TO_MELTED_EDGE_OF_HEIGHT = 0.03
OPENING_KEEPS_OFF_STAYS_OF_HEIGHT, KEEPING_OFF_SOFT_OF_HEIGHT = 0.03, 0.006

FLARE_SETTLES: Seconds = 0.3
CORE_GONE_PART_WAY = 0.6
STAYS_LIT_LESS_BY = 0.6
LINES_LEAVE_FROM, LINES_GONE_AT = 0.6, 0.98
MELTING_EDGE_FORMS_BY = 0.35
MELTING_FROM, MELTED_AT = 0.25, 0.8
LINES_THICKEN_WITH_ZOOM = 0.75
LINES_DIM_AS_THEY_THICKEN = 0.1
DARK_LIFTS_OUTWARD, DARK_LIFTS_OVER = 0.7, 0.6
BLUR_SIGMA_AT_FULL_SIZE = 4

type FrameShare = Annotated[float, Field(ge=-0.5, le=1.5)]
type PointOnLine = tuple[FrameShare, FrameShare]
type LineOfPoints = Annotated[list[PointOnLine], Field(min_length=2, max_length=40)]
type ClosedOutline = Annotated[list[PointOnLine], Field(min_length=3, max_length=60)]
type OpenSecond = Annotated[float, Field(ge=0)]


class Times(NamedTuple):
    opens: list[Seconds]
    opens_in: Seconds
    lines_lit: Seconds
    flies_from: Seconds
    lines_stay: Seconds
    end: Seconds


def _length_to_fly_after(fps: float, second: Seconds) -> Seconds:
    frames = math.ceil((second + FLIGHT_SECONDS_AT_LEAST - 1e-6) * fps) + 1
    return math.ceil(round(frames / fps * 100, 6)) / 100


def _times(
    on: Window,
    count: int,
    opens: float | list[float],
    opens_in: Seconds,
    lines_lit: Seconds,
    flies_from: Seconds | None,
    lines_stay: Seconds,
    has_opening: bool,
) -> Times:
    each = opens if isinstance(opens, list) else [opens] * count
    if len(each) != count:
        raise UserError(
            f"opens has {len(each)} seconds but the {count} lines make {count} areas. "
            f"Fix: give opens {count} seconds, or one second for all areas"
        )
    end = (on.frames - 1) / on.fps
    latest = end - FLIGHT_SECONDS_AT_LEAST
    latest_to_suggest = math.floor((latest + 1e-6) * 100) / 100
    opened = [(f"area {number}", at + opens_in) for number, at in enumerate(each, 1)]
    opened.append(("the light on the lines", lines_lit))
    if has_opening:
        opened.append(("opening", lines_lit + opens_in))
    last = max(done for _, done in opened)
    flight = last if flies_from is None else flies_from
    length = _length_to_fly_after(on.fps, max(last, flight))
    for what, done in opened:
        if done > latest + 1e-6:
            sooner = f", or have it done by {latest_to_suggest:.2f} s"
            raise UserError(
                f"{what} is done at {done:.2f} s, too late: the flight needs "
                f"{FLIGHT_SECONDS_AT_LEAST} s before the end at {end:.2f} s. Fix: a "
                f"length of at least {length:.2f} s{sooner if latest > 0 else ''}"
            )
    if flight > latest + 1e-6:
        raise UserError(
            f"flies_from {flight:.2f} s leaves no time to fly. Fix: flies_from at most "
            f"{latest_to_suggest:.2f}, or a length of at least {length:.2f} s"
        )
    return Times(each, opens_in, lines_lit, flight, lines_stay, end)


def _first_frame_grey(on: Window, video: Path) -> line_snapping.Grey:
    raw = run_tool("ffmpeg", "-i", video, "-f", "rawvideo", "-pix_fmt", "gray")
    return np.frombuffer(raw, np.uint8)[: on.width * on.height].reshape(
        on.height, on.width
    )


def _gentle_corners_rounded(outline: between.Pixels) -> between.Pixels:
    for _ in range(ROUNDING_PASSES):
        back = np.roll(outline, 1, axis=0) - outline
        ahead = np.roll(outline, -1, axis=0) - outline
        lengths = np.hypot(*back.T) * np.hypot(*ahead.T)
        turns_little = -(back * ahead).sum(axis=1) > lengths * np.cos(GENTLE_TURN)
        outline = np.array(
            [
                corner
                for point, to_last, to_next, gentle in zip(
                    outline, back, ahead, turns_little, strict=True
                )
                for corner in (
                    (point + to_last / 4, point + to_next / 4) if gentle else (point,)
                )
            ]
        )
    return outline


def _pixels(on: Window, points: list[tuple[float, float]]) -> between.Pixels:
    return np.array(points, float) * (on.width, on.height)


def _without_repeats(points: between.Pixels, *, closed: bool) -> between.Pixels:
    moved = np.hypot(*np.diff(points, axis=0).T) > 1e-9
    kept: between.Pixels = points[np.concatenate(([True], moved))]
    if closed and len(kept) > 1 and np.hypot(*(kept[-1] - kept[0])) <= 1e-9:
        return kept[:-1]
    return kept


def _distinct_line(number: int, points: list[PointOnLine]) -> list[PointOnLine]:
    kept = _without_repeats(np.array(points, float), closed=False)
    if len(kept) < 2:
        raise UserError(
            f"line {number} has one point, repeated. Fix: give it 2 or more different "
            "points"
        )
    return [(x, y) for x, y in kept.tolist()]


def _outline_pixels(
    on: Window, name: str, points: list[tuple[float, float]]
) -> between.Pixels:
    def pushed(share: float) -> float:
        if share <= 0.002:
            return min(share, -PAST_THE_EDGE)
        if share >= 0.998:
            return max(share, 1 + PAST_THE_EDGE)
        return share

    pixels = _pixels(on, [(pushed(x), pushed(y)) for x, y in points])
    outline = _without_repeats(pixels, closed=True)
    if len(outline) < 3:
        raise UserError(
            f"{name} has fewer than 3 different points. Fix: give it 3 or more"
        )
    return outline


class Flight(NamedTuple):
    zoom_at_the_end: float
    starts: Seconds
    end: Seconds

    def part(self, seconds: Seconds) -> float:
        return float(np.clip((seconds - self.starts) / (self.end - self.starts), 0, 1))

    def zoom(self, seconds: Seconds) -> float:
        return float(self.zoom_at_the_end ** (self.part(seconds) ** 2))

    def light_left(self, seconds: Seconds) -> float:
        return float(1 - smooth(LINES_LEAVE_FROM, LINES_GONE_AT, self.part(seconds)))


def _grid_to_measure_on(frame: between.Frame) -> Grid:
    cell = max(1, round(frame.height / ROWS_TO_MEASURE_ON))
    down, across = np.mgrid[
        0 : frame.height // cell + 2 * MARGIN_CELLS,
        0 : frame.width // cell + 2 * MARGIN_CELLS,
    ].astype(float)
    return Grid(
        (across + 0.5 - MARGIN_CELLS) * cell, (down + 0.5 - MARGIN_CELLS) * cell
    )


def _zoom_at_the_end(stays: between.Pixels | None, frame: between.Frame) -> float:
    if stays is None:
        return ZOOM_WHEN_NOTHING_STAYS
    grid = _grid_to_measure_on(frame)
    mask = between.filled(stays, grid, EDGE_SOFT_OF_HEIGHT * frame.height)
    needed = between.zoom_that_clears(mask, frame, grid) * 1.03
    if needed > MOST_ZOOM:
        raise UserError(
            "stays reaches the centre or comes too close to it, so growing about the "
            "centre never takes it off the frame. Fix: keep stays farther from centre"
        )
    return max(needed, ZOOM_WHEN_NOTHING_STAYS)


class Prepared(NamedTuple):
    frame: between.Frame
    grid: Grid
    curves: list[between.Pixels]
    closed_opening: between.Pixels | None
    distance_from_centre: Plane
    areas: list[between.Field]
    reaches: list[float]
    opening: between.Field | None
    opening_reach: float
    lines: list[between.NearLine]
    outline: between.NearLine | None
    outline_distance_from_centre: between.Field | None
    burning: between.Field
    away_from_burning: between.Field


def _burning(
    frame: between.Frame,
    distance_from_centre: Plane,
    opening: between.Field | None,
    cell: float,
) -> tuple[between.Field, between.Field]:
    if opening is None:
        disc = DISC_WITHOUT_OPENING_OF_HEIGHT * frame.height
        opening = np.clip((disc - distance_from_centre) / cell + 0.5, 0, 1).astype(
            np.float32
        )
    outside = (opening < 0.5).astype(np.uint8)
    away = cv2.distanceTransform(outside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    return opening, np.asarray(away * cell, np.float32)


def _prepared(
    frame: between.Frame,
    grid: Grid,
    lines: list[between.Pixels],
    opening: between.Pixels | None,
) -> Prepared:
    distance_from_centre = np.hypot(grid.x - frame.centre[0], grid.y - frame.centre[1])
    soft = EDGE_SOFT_OF_HEIGHT * frame.height
    areas = between.areas(lines, frame, grid, soft)
    reaches = [
        between.farthest(each, distance_from_centre, frame, grid) for each in areas
    ]
    mask, reach, outline, outline_distance_from_centre, closed = (
        None,
        0.0,
        None,
        None,
        None,
    )
    glow_reach = GLOW_REACH_OF_HEIGHT * frame.height
    if opening is not None:
        mask = between.filled(opening, grid, soft)
        reach = between.farthest(mask, distance_from_centre, frame, grid)
        closed = np.vstack([opening, opening[:1]])
        outline = between.near(closed, grid, glow_reach)
        outline_distance_from_centre = distance_from_centre.ravel()[
            outline.cells
        ].astype(np.float32)
    near = [between.near(line, grid, glow_reach) for line in lines]
    burning, away = _burning(frame, distance_from_centre, mask, between.cell_size(grid))
    return Prepared(
        frame,
        grid,
        lines,
        closed,
        distance_from_centre,
        areas,
        reaches,
        mask,
        reach,
        near,
        outline,
        outline_distance_from_centre,
        burning,
        away,
    )


class Lit(NamedTuple):
    lines: between.Field
    outline: between.Field
    spark: between.Field
    fronts: between.Field
    opening_front: between.Field
    opening_glare: between.Field
    flare: between.Field
    opened: between.Field


def _grown(points: between.Pixels, frame: between.Frame, zoom: float) -> between.Pixels:
    grown: between.Pixels = frame.centre + (points - frame.centre) * zoom
    return grown


def _widening(zoom: float) -> float:
    return float(zoom**LINES_THICKEN_WITH_ZOOM)


def _line_light(
    distance: between.Field, height: int, width: float, glow: float, cell: float
) -> between.Field:
    core = np.clip((width * height / 2 - distance) / cell + 0.5, 0, 1)
    near = np.exp(-((distance / (GLOW_NEAR_OF_HEIGHT * height)) ** 2))
    far = np.exp(-((distance / (GLOW_FAR_OF_HEIGHT * height)) ** 2))
    light: between.Field = np.maximum(core, glow * (0.6 * near + 0.35 * far))
    return light


def _unmelted(part: float, melts: float, far_inside: Plane) -> Plane:
    edge = smooth(0, MELTING_EDGE_FORMS_BY, part) * (1 - far_inside)
    whole = smooth(MELTING_FROM, MELTED_AT, part)
    return np.asarray((1 - melts * edge) * (1 - melts * whole))


def _single(values: Plane | between.Field) -> between.Field:
    return np.asarray(values, np.float32)


def _added(one: between.Field, other: between.Field) -> between.Field:
    both: between.Field = 1 - (1 - one) * (1 - other)
    return both


class Drawing(NamedTuple):
    on: Window
    prepared: Prepared
    times: Times
    line_width: float
    glow: float
    cell: float
    light_at_centre: float
    starts_dark: float

    def _front(
        self, mask: between.Field, reach: float, opens: Seconds, seconds: Seconds
    ) -> tuple[between.Field, between.Field]:
        part = float(np.clip((seconds - opens) / self.times.opens_in, 0, 1))
        if part in (0, 1):
            return (mask * part).astype(np.float32), np.zeros_like(mask)
        soft = OPENING_FRONT_SOFT_OF_HEIGHT * self.on.height
        front = part * (reach + soft)
        distance_from_centre = self.prepared.distance_from_centre
        cleared = mask * smooth(0, soft, front - distance_from_centre)
        strength = float(smooth(0, 0.2, part) * (1 - smooth(0.65, 1, part)))
        ring = np.exp(
            -(((distance_from_centre - (front - soft / 2)) / (0.3 * soft)) ** 2)
        )
        shine = self.glow * strength * mask * ring
        return cleared.astype(np.float32), shine.astype(np.float32)

    def _running_light(
        self,
        light: between.Field,
        near: between.NearLine,
        travelled: between.Field,
        length: float,
        fade: float | between.Field,
        seconds: Seconds,
        width: float,
        widening: float,
    ) -> None:
        part = float(np.clip(seconds / self.times.lines_lit, 0, 1))
        head = part * (length + LIGHT_FRONT_SOFT_OF_HEIGHT * self.on.height)
        visible = np.clip(
            (head - travelled) / (LIGHT_FRONT_SOFT_OF_HEIGHT * self.on.height), 0, 1
        )
        front = np.exp(
            -(((head - travelled) / (BRIGHT_FRONT_OF_HEIGHT * self.on.height)) ** 2)
        )
        boost = 1 + 0.8 * front * float(1 - smooth(0.85, 1, part))
        profile = _line_light(
            near.distance, self.on.height, width, self.glow, self.cell / widening
        )
        dimmed = widening**-LINES_DIM_AS_THEY_THICKEN
        value = np.clip(profile * visible * boost * fade, 0, 1) * dimmed
        flat = light.ravel()
        flat[near.cells] = np.maximum(flat[near.cells], value.astype(np.float32))

    def _near_the_grown(self, line: between.Pixels, zoom: float) -> between.NearLine:
        frame, widening = self.prepared.frame, _widening(zoom)
        reach = GLOW_REACH_OF_HEIGHT * frame.height * widening
        grown = _fewer_points(_grown(line, frame, zoom), reach / 4)
        near = between.near(grown, self.prepared.grid, reach)
        return between.NearLine(
            near.cells,
            near.distance / widening,
            near.along / zoom,
            near.length / zoom,
        )

    def _fade(self, opened_by: Seconds, seconds: Seconds) -> float:
        starts = opened_by + self.times.opens_in
        gone = np.clip((seconds - starts) / (self.times.lines_stay + 1e-6), 0, 1)
        return float(1 - gone**3)

    def _fade_beside_each_area(self, seconds: Seconds) -> between.Field:
        beside = zip(self.prepared.areas, self.times.opens, strict=True)
        fade = sum(area * self._fade(opens, seconds) for area, opens in beside)
        return np.asarray(fade, np.float32)

    def _lines(self, seconds: Seconds, zoom: float) -> between.Field:
        light = np.zeros(self.prepared.distance_from_centre.shape, np.float32)
        for number, curve in enumerate(self.prepared.curves):
            near = self.prepared.lines[number]
            if zoom > 1:
                near = self._near_the_grown(curve, zoom)
            beside = max(self.times.opens[number - 1], self.times.opens[number])
            self._running_light(
                light,
                near,
                near.along,
                near.length,
                self._fade(beside, seconds),
                seconds,
                self.line_width,
                _widening(zoom),
            )
        return light

    def _outline(self, seconds: Seconds, zoom: float) -> between.Field:
        prepared = self.prepared
        light = np.zeros(prepared.distance_from_centre.shape, np.float32)
        near, distance_from_centre = (
            prepared.outline,
            prepared.outline_distance_from_centre,
        )
        closed = prepared.closed_opening
        if near is None or distance_from_centre is None or closed is None:
            return light
        fade = self._fade_beside_each_area(seconds)
        if zoom > 1:
            near = self._near_the_grown(closed, zoom)
            x, y = _shrunk(prepared.grid, prepared.frame, zoom)
            fade = _read_at(fade, x, y, self.cell)
            apart = np.hypot(x - prepared.frame.centre[0], y - prepared.frame.centre[1])
            distance_from_centre = apart.ravel()[near.cells].astype(np.float32)
        self._running_light(
            light,
            near,
            distance_from_centre,
            prepared.opening_reach,
            fade.ravel()[near.cells],
            seconds,
            self.line_width * OUTLINE_WIDER_THAN_LINES,
            _widening(zoom),
        )
        return light

    def darkness(self, x: Plane, y: Plane, seconds: Seconds) -> Plane:
        frame, lit = self.prepared.frame, self.times.lines_lit
        across, down = frame.centre
        farthest = np.hypot(
            max(across, frame.width - across), max(down, frame.height - down)
        )
        arrives = (
            DARK_LIFTS_OUTWARD
            * lit
            * np.clip(np.hypot(x - across, y - down) / farthest, 0, 1)
        )
        lifted = smooth(arrives, arrives + DARK_LIFTS_OVER * lit, seconds)
        return np.asarray(self.starts_dark * (1 - lifted), float)

    def _all_open_at(self) -> Seconds:
        last = max(self.times.opens)
        if self.prepared.opening is not None:
            last = max(last, self.times.lines_lit)
        return last + self.times.opens_in

    def _glare(self, seconds: Seconds) -> tuple[between.Field, between.Field]:
        prepared, height = self.prepared, self.on.height
        dark = self._all_open_at()
        if self.light_at_centre == 0 or seconds >= dark:
            nothing = np.zeros_like(prepared.burning)
            return nothing, nothing
        thins_from = min(self.times.lines_lit, dark / 2)
        core_gone = thins_from + CORE_GONE_PART_WAY * (dark - thins_from)
        core = prepared.burning * float(1 - smooth(thins_from, core_gone, seconds))
        away = prepared.away_from_burning / (HALO_REACH_OF_HEIGHT * height)
        halo = HALO_STRENGTH * np.exp(-(away**2))
        halo *= float(1 - smooth(thins_from, dark, seconds))
        settling = float(1 - smooth(0, min(FLARE_SETTLES, dark), seconds)) ** 2
        flare = settling * np.exp(
            -((prepared.distance_from_centre / (FLARE_REACH_OF_HEIGHT * height)) ** 2)
        )
        return (
            _single(self.light_at_centre * _added(core, _single(halo))),
            _single(self.light_at_centre * flare),
        )

    def light_at(self, seconds: Seconds, zoom: float) -> Lit:
        prepared, times = self.prepared, self.times
        opened = np.zeros(prepared.distance_from_centre.shape, np.float32)
        fronts = np.zeros_like(opened)
        for mask, reach, opens in zip(
            prepared.areas, prepared.reaches, times.opens, strict=True
        ):
            cleared, shine = self._front(mask, reach, opens, seconds)
            opened += cleared
            fronts = _added(fronts, shine)
        opening_front = np.zeros_like(opened)
        if prepared.opening is not None:
            cleared, opening_front = self._front(
                prepared.opening, prepared.opening_reach, times.lines_lit, seconds
            )
            opened = np.maximum(opened, cleared)
        spark = float(
            smooth(0, 0.3 * times.lines_lit, seconds)
            * (1 - smooth(0.5 * times.lines_lit, 2 * times.lines_lit, seconds))
        )
        from_centre = prepared.distance_from_centre / (
            CENTRE_GLOW_OF_HEIGHT * self.on.height
        )
        centre = (self.glow * spark * np.exp(-(from_centre**2))).astype(np.float32)
        return Lit(
            self._lines(seconds, zoom),
            self._outline(seconds, zoom),
            centre,
            fronts,
            opening_front,
            *self._glare(seconds),
            np.clip(opened, 0, 1),
        )


def _blurred(field: between.Field, sigma: float) -> between.Field:
    shrink = max(1, int(sigma / BLUR_SIGMA_AT_FULL_SIZE))
    height, width = field.shape
    if shrink > 1:
        small = (-(-width // shrink), -(-height // shrink))
        field = np.asarray(
            cv2.resize(field, small, interpolation=cv2.INTER_AREA), np.float32
        )
    blurred = cv2.GaussianBlur(field, (0, 0), max(sigma / shrink, 0.01))
    if shrink > 1:
        blurred = cv2.resize(blurred, (width, height), interpolation=cv2.INTER_LINEAR)
    return np.asarray(blurred, np.float32)


def _shrunk(grid: Grid, frame: between.Frame, zoom: float) -> Grid:
    return Grid(
        *(
            middle + (at - middle) / zoom
            for at, middle in zip(grid, frame.centre, strict=True)
        )
    )


def _near_what_stays(
    in_front: between.Field, height: int, cell: float
) -> between.Field:
    outside = (in_front < 0.5).astype(np.uint8)
    away = cv2.distanceTransform(outside, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
    soft = KEEPING_OFF_SOFT_OF_HEIGHT * height
    near = (OPENING_KEEPS_OFF_STAYS_OF_HEIGHT * height + soft - away * cell) / (
        2 * soft
    )
    return np.asarray(np.clip(near, 0, 1), np.float32)


def _fewer_points(line: between.Pixels, apart: float) -> between.Pixels:
    travelled = np.concatenate(([0], np.cumsum(np.hypot(*np.diff(line, axis=0).T))))
    _, firsts = np.unique(np.floor(travelled / apart), return_index=True)
    kept: between.Pixels = line[np.union1d(firsts, [len(line) - 1])]
    return kept


def _read_at(field: between.Field, x: Plane, y: Plane, cell: float) -> between.Field:
    across, down = (
        (at / cell + MARGIN_CELLS - 0.5).astype(np.float32) for at in (x, y)
    )
    read = cv2.remap(
        field, across, down, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE
    )
    return np.asarray(read, np.float32)


@transition(
    examples=[
        {
            "centre": [0.5, 0.5],
            "lines": [
                [[0.52, 0.47], [1.0, 0.1]],
                [[0.52, 0.53], [1.0, 0.9]],
                [[0.48, 0.53], [0.0, 0.9]],
                [[0.48, 0.47], [0.0, 0.1]],
            ],
            "opens": [0.2, 0.3, 0.25, 0.3],
            "opens_in": 0.2,
            "lines_lit": 0.2,
        },
        {
            "centre": [0.5, 0.45],
            "lines": [[[0.5, 0.4], [0.5, 0.0]], [[0.5, 0.5], [0.5, 1.0]]],
            "opens": 1.2,
            "opening": [[0.4, 0.4], [0.6, 0.4], [0.6, 0.5], [0.4, 0.5]],
            "stays": [[0, 0.8], [1, 0.8], [1, 1], [0, 1]],
            "colour": "#80c0ff",
        },
    ],
    length=3,
)
def open_along_lines(
    on: Window,
    centre: Annotated[
        tuple[Fraction, Fraction],
        Field(
            description="[x, y] of the point the lines run out from, as parts of the "
            "frame."
        ),
    ],
    lines: Annotated[
        list[LineOfPoints],
        Field(
            min_length=2,
            max_length=24,
            description="2 to 24 real lines of the shot before, such as seams, spokes, "
            "veins or roof bars. Each is 2 to 40 points [x, y] in parts of the frame "
            "(-0.5 to 1.5, so it may end off the frame), from near the centre "
            "outwards. In any order: they are sorted clockwise from the first by the "
            "angle at which each ends, and area 1 is between line 1 and the next one "
            "clockwise. A line that stops inside the frame is continued straight as "
            "the border of its areas, but not lit there.",
        ),
    ],
    opens: Annotated[
        OpenSecond | list[OpenSecond],
        Field(
            description="The second of the join at which the areas start to open "
            "onto the next shot: one for all, or a list with one per area."
        ),
    ],
    opens_in: Annotated[
        Seconds,
        Field(gt=0, description="Seconds an area takes to clear from the centre out."),
    ] = 0.35,
    lines_lit: Annotated[
        Seconds,
        Field(
            gt=0,
            description="Second by which the light has run from the centre to the end "
            "of every line.",
        ),
    ] = 0.6,
    flies_from: Annotated[
        Seconds | None,
        Field(
            ge=0,
            exclude_if=lambda second: second is None,
            description="Second from which the shot before, its lines and stays grow "
            "about the centre until all has left the frame. Left out: when the last "
            "area has opened.",
        ),
    ] = None,
    lines_stay: Annotated[
        Seconds,
        Field(
            ge=0,
            description="Seconds a line's light lasts after both areas beside it "
            "have opened: it holds, then goes. Long enough, the lines and the "
            "outline of opening stay lit into the flight, where they grow thicker "
            "and soft as they leave.",
        ),
    ] = 0.4,
    opening: Annotated[
        ClosedOutline | None,
        Field(
            exclude_if=lambda outline: outline is None,
            description="A closed outline round the centre, such as a mouth or a hub: "
            "[x, y] points in parts of the frame, rounded where it bends gently and "
            "sharp at a sharp corner. It opens at lines_lit.",
        ),
    ] = None,
    stays: Annotated[
        ClosedOutline | None,
        Field(
            exclude_if=lambda outline: outline is None,
            description="A closed outline that keeps showing the shot before in front "
            "of everything, such as the ground or cloth in front: [x, y] points in "
            "parts of the frame. Keep it clear of the centre.",
        ),
    ] = None,
    stays_melts: Annotated[
        Fraction,
        Field(
            exclude_if=lambda share: share == 0,
            description="How much stays melts into the next shot while it flies, its "
            "edge first. At 0 it leaves the frame with a clear edge, which shows as a "
            "band when the next shot is dark beside it.",
        ),
    ] = 0,
    colour: Annotated[
        Colour, Field(description="The colour of the light.")
    ] = "#ffb347",
    line: Annotated[
        float,
        Field(
            gt=0,
            le=0.02,
            description="Width of the bright core of a line, part of the frame's height.",
        ),
    ] = 0.003,
    glow: Annotated[
        Fraction, Field(description="How strong the soft glow is. 0 leaves thin lines.")
    ] = 0.7,
    light_at_centre: Annotated[
        Fraction,
        Field(
            exclude_if=lambda share: share == 0,
            description="How fiercely opening, or a small disc at centre when there "
            "is none, burns with near-white light of the colour from the first "
            "frame, with a wide glow on the shot before. At 1 the first frame is "
            "mostly glare, like the end of a push into a flame, and settles within "
            "0.3 s, which hides the cut before it, so the first frame is no longer "
            "exactly the shot before. The light thins out while the areas open and "
            "is gone when the last has opened. stays is lit less.",
        ),
    ] = 0,
    behind_dark_things: Annotated[
        Fraction,
        Field(
            exclude_if=lambda share: share == 0,
            description="How much the light of the lines and of opening's outline "
            "is hidden where the next shot is dark, in areas that have opened, so "
            "that a dark thing there, such as a balloon or a tree, passes in front "
            "of the lines.",
        ),
    ] = 0,
    starts_dark: Annotated[
        Fraction,
        Field(
            exclude_if=lambda share: share == 0,
            description="How much darker the shot before starts. It comes to its own "
            "light as the light runs out along the lines, near the centre first and "
            "then outwards, all of it soon after lines_lit, so the first frame is no "
            "longer exactly the shot before.",
        ),
    ] = 0,
    snap: Annotated[
        bool,
        Field(
            description="Move each line sideways, by up to about 1.2% of the height, "
            "onto the nearest dark or bright line of the join's first frame. A line "
            "with no clear one near it stays as given."
        ),
    ] = True,
) -> str:
    """Light runs out from a point along real lines of the shot before, the areas between them open onto the next shot, and the lines fly out of the frame. The shot before should be held still (freeze), because the lines don't follow movement. Place it with align after."""
    times = _times(
        on,
        len(lines),
        opens,
        opens_in,
        lines_lit,
        flies_from,
        lines_stay,
        opening is not None,
    )
    lines = [_distinct_line(number, each) for number, each in enumerate(lines, 1)]
    if snap and on.grey_first_frame:
        grey = _first_frame_grey(on, on.grey_first_frame("a"))
        lines = line_snapping.snapped_to_lines(grey, lines)
    lines = [[(round(x, 5), round(y, 5)) for x, y in each] for each in lines]
    frame = between.Frame(
        on.width, on.height, (centre[0] * on.width, centre[1] * on.height)
    )
    curves = between.sorted_clockwise(
        [
            line_snapping.curve_through(_pixels(on, each), on.height / 200)
            for each in lines
        ],
        frame,
    )
    opening_pixels = (
        None
        if opening is None
        else _gentle_corners_rounded(_outline_pixels(on, "opening", opening))
    )
    stays_pixels = None if stays is None else _outline_pixels(on, "stays", stays)

    flight = Flight(_zoom_at_the_end(stays_pixels, frame), times.flies_from, times.end)
    ready: list[Drawing] = []

    def draw(grid: Grid, number: int) -> Picture:
        cell = between.cell_size(grid)
        if not ready:
            prepared = _prepared(frame, grid, curves, opening_pixels)
            ready.append(
                Drawing(
                    on,
                    prepared,
                    times,
                    line,
                    glow,
                    cell,
                    light_at_centre,
                    starts_dark,
                )
            )
        seconds = number / on.fps
        zoom = flight.zoom(seconds)
        x, y = _shrunk(grid, frame, zoom)
        lit = ready[0].light_at(seconds, zoom)
        opened, spark, fronts, opening_front, opening_glare, flare = (
            _read_at(field, x, y, cell)
            for field in (
                lit.opened,
                lit.spark,
                lit.fronts,
                lit.opening_front,
                lit.opening_glare,
                lit.flare,
            )
        )
        part = flight.part(seconds)
        in_front = still_shown = hides_light = np.zeros_like(opened)
        if stays_pixels is not None:
            grown = _grown(stays_pixels, frame, zoom)
            soft = (
                EDGE_SOFT_OF_HEIGHT + STAYS_SOFT_IN_FLIGHT_OF_HEIGHT * part**2
            ) * on.height
            in_front = still_shown = hides_light = between.filled(grown, grid, soft)
            if stays_melts and part > 0:
                reach = MELTING_EDGE_REACH_OF_HEIGHT * on.height
                far_inside = smooth(0.5, 1, between.filled(grown, grid, reach))
                melting = _unmelted(part, stays_melts, far_inside)
                still_shown = _single(in_front * melting)
                fade = LIGHT_FADES_TO_MELTED_EDGE_OF_HEIGHT * on.height
                beside = smooth(0, 0.5, between.filled(grown, grid, fade))
                formed = stays_melts * smooth(0, MELTING_EDGE_FORMS_BY, part)
                hides_light = _single(np.maximum(in_front, formed * beside))
        kept_off = np.ones_like(opened)
        clearance = float(smooth(times.lines_lit, times.lines_lit + opens_in, seconds))
        if stays_pixels is not None and opening_pixels is not None and clearance > 0:
            near_stays = _near_what_stays(in_front, on.height, cell)
            kept_off = _single(1 - clearance * near_stays)
        fronts = _added(fronts, _single(opening_front * kept_off))
        outline = np.maximum(lit.outline * kept_off, spark)
        glare = _added(_single(opening_glare * kept_off), flare)

        def shining(shown: float | between.Field) -> between.Field:
            light = _single(np.maximum(lit.lines, outline) * flight.light_left(seconds))
            if part > 0:
                light = _blurred(
                    light, FLIGHT_SOFT_OF_HEIGHT * on.height * part**2 / cell
                )
            light = _single(light * shown)
            spread = _blurred(light, BLOOM_SPREAD_OF_HEIGHT * on.height / cell)
            strength = glow * BLOOM_STRENGTH / _widening(zoom)
            bloom = _single(np.clip(strength * spread, 0, 1))
            behind_stays = _single(_added(light, fronts) * (1 - hides_light))
            lit_less = 1 - STAYS_LIT_LESS_BY * in_front
            around = _single(_added(glare, bloom) * lit_less)
            return _added(behind_stays, around)

        shine = shining(1)
        hidden = None
        if behind_dark_things:
            hidden = shine - shining(1 - behind_dark_things * opened * (1 - in_front))
        over_share = np.maximum(still_shown, 1 - opened)
        shade = None
        if starts_dark:
            shade = ready[0].darkness(x, y, seconds) * over_share
        if number == on.frames - 1:
            opened, shine, in_front = (
                np.ones_like(opened),
                np.zeros_like(shine),
                np.zeros_like(in_front),
            )
            hidden = shade = None
            over_share = np.zeros_like(opened)
        return Picture(
            under=Look("next", grid.x, grid.y),
            over=Look("before", x, y),
            over_share=over_share,
            shade=shade,
            shine=shine.astype(float),
            shine_hidden_by_dark=None if hidden is None else hidden.astype(float),
        )

    made_from = [
        centre,
        lines,
        opening,
        stays,
        stays_melts,
        list(times),
        line,
        glow,
        light_at_centre,
        behind_dark_things,
        starts_dark,
    ]
    return warped(
        on,
        NAME,
        made_from,
        draw,
        shine_colour=colour,
        hides_in_dark=behind_dark_things > 0,
    )
