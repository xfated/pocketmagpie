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
ROWS_TO_MEASURE_ON = 320
PAST_THE_EDGE = 0.05

# All parts of the frame's height, picked by eye on 720x1280 footage of cloth seams.
EDGE_SOFT = 0.0012
OPENING_FRONT_SOFT = 0.09
LIGHT_FRONT_SOFT = 0.02
BRIGHT_FRONT = 0.05
GLOW_REACH = 0.028
GLOW_NEAR, GLOW_FAR = 0.006, 0.016
CENTRE_GLOW = 0.055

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
    opened = [(f"area {number}", at + opens_in) for number, at in enumerate(each, 1)]
    opened.append(("the light on the lines", lines_lit))
    if has_opening:
        opened.append(("opening", lines_lit + opens_in))
    for what, done in opened:
        if done > latest + 1e-6:
            raise UserError(
                f"{what} is done at {done:.2f} s, too late: the flight needs "
                f"{FLIGHT_SECONDS_AT_LEAST} s before the end at {end:.2f} s. Fix: a "
                f"length of at least {done + FLIGHT_SECONDS_AT_LEAST + 1 / on.fps:.2f} "
                f"s, or have it done by {latest:.2f} s"
            )
    last = max(done for _, done in opened)
    flight = last if flies_from is None else flies_from
    if flight > latest + 1e-6:
        raise UserError(
            f"flies_from {flight:.2f} s leaves no time to fly. Fix: flies_from at most "
            f"{latest:.2f}, or a longer length"
        )
    return Times(each, opens_in, lines_lit, flight, lines_stay, end)


def _first_frame_grey(on: Window, video: Path) -> line_snapping.Grey:
    raw = run_tool("ffmpeg", "-i", video, "-f", "rawvideo", "-pix_fmt", "gray")
    return np.frombuffer(raw, np.uint8)[: on.width * on.height].reshape(
        on.height, on.width
    )


def _pixels(on: Window, points: list[tuple[float, float]]) -> between.Pixels:
    return np.array(points, float) * (on.width, on.height)


def _outline_pixels(on: Window, points: list[tuple[float, float]]) -> between.Pixels:
    def pushed(share: float) -> float:
        if share <= 0.002:
            return min(share, -PAST_THE_EDGE)
        if share >= 0.998:
            return max(share, 1 + PAST_THE_EDGE)
        return share

    return _pixels(on, [(pushed(x), pushed(y)) for x, y in points])


class Flight(NamedTuple):
    zoom_at_the_end: float
    starts: Seconds
    end: Seconds

    def part(self, seconds: Seconds) -> float:
        return float(np.clip((seconds - self.starts) / (self.end - self.starts), 0, 1))

    def zoom(self, seconds: Seconds) -> float:
        return float(self.zoom_at_the_end ** (self.part(seconds) ** 2))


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
    mask = between.filled(stays, grid, EDGE_SOFT * frame.height)
    needed = between.zoom_that_clears(mask, frame, grid) * 1.03
    if needed > MOST_ZOOM:
        raise UserError(
            "stays reaches the centre or comes too close to it, so growing about the "
            "centre never takes it off the frame. Fix: keep stays farther from centre"
        )
    return max(needed, ZOOM_WHEN_NOTHING_STAYS)


class Prepared(NamedTuple):
    radius: Plane
    areas: list[between.Field]
    reaches: list[float]
    opening: between.Field | None
    opening_reach: float
    lines: list[between.NearLine]
    outline: between.NearLine | None
    outline_radius: between.Field | None


def _prepared(
    frame: between.Frame,
    grid: Grid,
    lines: list[between.Pixels],
    opening: between.Pixels | None,
) -> Prepared:
    radius = np.hypot(grid.x - frame.centre[0], grid.y - frame.centre[1])
    soft = EDGE_SOFT * frame.height
    areas = between.areas(lines, frame, grid, soft)
    reaches = [between.farthest(each, radius, frame, grid) for each in areas]
    mask, reach, outline, outline_radius = None, 0.0, None, None
    glow_reach = GLOW_REACH * frame.height
    if opening is not None:
        mask = between.filled(opening, grid, soft)
        reach = between.farthest(mask, radius, frame, grid)
        closed = np.vstack([opening, opening[:1]])
        outline = between.near(closed, grid, glow_reach)
        outline_radius = radius.ravel()[outline.cells].astype(np.float32)
    near = [between.near(line, grid, glow_reach) for line in lines]
    return Prepared(radius, areas, reaches, mask, reach, near, outline, outline_radius)


class Lit(NamedTuple):
    colour_strength: between.Field
    opened: between.Field


def _line_light(
    distance: between.Field, height: int, width: float, glow: float, cell: float
) -> between.Field:
    core = np.clip((width * height / 2 - distance) / cell + 0.5, 0, 1)
    near = np.exp(-((distance / (GLOW_NEAR * height)) ** 2))
    far = np.exp(-((distance / (GLOW_FAR * height)) ** 2))
    light: between.Field = np.maximum(0.85 * core, glow * (0.6 * near + 0.3 * far))
    return light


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

    def _front(
        self, mask: between.Field, reach: float, opens: Seconds, seconds: Seconds
    ) -> tuple[between.Field, between.Field]:
        part = float(np.clip((seconds - opens) / self.times.opens_in, 0, 1))
        if part in (0, 1):
            return (mask * part).astype(np.float32), np.zeros_like(mask)
        soft = OPENING_FRONT_SOFT * self.on.height
        front = part * (reach + soft)
        radius = self.prepared.radius
        cleared = mask * smooth(0, soft, front - radius)
        strength = float(smooth(0, 0.2, part) * (1 - smooth(0.65, 1, part)))
        ring = np.exp(-(((radius - (front - soft / 2)) / (0.3 * soft)) ** 2))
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
    ) -> None:
        part = float(np.clip(seconds / self.times.lines_lit, 0, 1))
        head = part * (length + LIGHT_FRONT_SOFT * self.on.height)
        visible = np.clip(
            (head - travelled) / (LIGHT_FRONT_SOFT * self.on.height), 0, 1
        )
        front = np.exp(-(((head - travelled) / (BRIGHT_FRONT * self.on.height)) ** 2))
        boost = 1 + 0.8 * front * float(1 - smooth(0.85, 1, part))
        width = self.line_width
        profile = _line_light(
            near.distance, self.on.height, width, self.glow, self.cell
        )
        value = np.clip(profile * visible * boost * fade, 0, 1).astype(np.float32)
        flat = light.ravel()
        flat[near.cells] = np.maximum(flat[near.cells], value)

    def _fade(self, opened_by: Seconds, seconds: Seconds) -> float:
        starts = opened_by + self.times.opens_in
        return float(1 - smooth(starts, starts + self.times.lines_stay + 1e-6, seconds))

    def _fade_beside_each_area(
        self, outline: between.NearLine, seconds: Seconds
    ) -> between.Field:
        beside = zip(self.prepared.areas, self.times.opens, strict=True)
        fade = sum(
            area.ravel()[outline.cells] * self._fade(opens, seconds)
            for area, opens in beside
        )
        return np.asarray(fade, np.float32)

    def at(self, seconds: Seconds) -> Lit:
        prepared, times = self.prepared, self.times
        opened = np.zeros(prepared.radius.shape, np.float32)
        fronts = np.zeros_like(opened)
        for mask, reach, opens in zip(
            prepared.areas, prepared.reaches, times.opens, strict=True
        ):
            cleared, shine = self._front(mask, reach, opens, seconds)
            opened += cleared
            fronts = _added(fronts, shine)
        if prepared.opening is not None:
            cleared, shine = self._front(
                prepared.opening, prepared.opening_reach, times.lines_lit, seconds
            )
            opened = np.maximum(opened, cleared)
            fronts = _added(fronts, shine)
        lines = np.zeros_like(opened)
        for number, near in enumerate(prepared.lines):
            beside = max(times.opens[number - 1], times.opens[number])
            fade = self._fade(beside, seconds)
            self._running_light(lines, near, near.along, near.length, fade, seconds)
        if prepared.outline is not None and prepared.outline_radius is not None:
            self._running_light(
                lines,
                prepared.outline,
                prepared.outline_radius,
                prepared.opening_reach,
                self._fade_beside_each_area(prepared.outline, seconds),
                seconds,
            )
        first_half = (times.flies_from + times.end) / 2
        in_flight = float(1 - smooth(times.flies_from, first_half, seconds))
        spark = float(
            smooth(0, 0.3 * times.lines_lit, seconds)
            * (1 - smooth(0.5 * times.lines_lit, 2 * times.lines_lit, seconds))
        )
        from_centre = prepared.radius / (CENTRE_GLOW * self.on.height)
        centre = (self.glow * spark * np.exp(-(from_centre**2))).astype(np.float32)
        lit_lines = (np.maximum(lines, centre) * in_flight).astype(np.float32)
        light = _added(lit_lines, fronts)
        return Lit(light, np.clip(opened, 0, 1))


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
            description="Seconds a line's light stays after both areas beside it "
            "have opened.",
        ),
    ] = 0.4,
    opening: Annotated[
        ClosedOutline | None,
        Field(
            exclude_if=lambda outline: outline is None,
            description="A closed outline round the centre, such as a mouth or a hub: "
            "[x, y] points in parts of the frame. It opens first, at lines_lit.",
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
    mouth = None if opening is None else _outline_pixels(on, opening)
    ground = None if stays is None else _outline_pixels(on, stays)

    flight = Flight(_zoom_at_the_end(ground, frame), times.flies_from, times.end)
    ready: list[Drawing] = []

    def draw(grid: Grid, number: int) -> Picture:
        cell = between.cell_size(grid)
        if not ready:
            prepared = _prepared(frame, grid, curves, mouth)
            ready.append(Drawing(on, prepared, times, line, glow, cell))
        seconds = number / on.fps
        zoom = flight.zoom(seconds)
        x, y = (
            middle + (at - middle) / zoom
            for at, middle in zip(grid, frame.centre, strict=True)
        )
        lit = ready[0].at(seconds)
        opened = _read_at(lit.opened, x, y, cell)
        shine = _read_at(lit.colour_strength, x, y, cell)
        in_front = np.zeros_like(opened)
        if ground is not None:
            grown = frame.centre + (ground - frame.centre) * zoom
            in_front = between.filled(grown, grid, EDGE_SOFT * on.height)
        if number == on.frames - 1:
            opened, shine, in_front = (
                np.ones_like(opened),
                np.zeros_like(shine),
                np.zeros_like(in_front),
            )
        return Picture(
            under=Look("next", grid.x, grid.y),
            over=Look("before", x, y),
            over_share=np.maximum(in_front, 1 - opened),
            shine=(shine * (1 - in_front)).astype(float),
        )

    made_from = [
        centre,
        lines,
        opening,
        stays,
        list(times),
        line,
        glow,
    ]
    return warped(on, NAME, made_from, draw, shine_colour=colour)
