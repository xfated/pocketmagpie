import math
from collections.abc import Sequence
from itertools import groupby, pairwise
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np

from pocketmagpie import maps
from pocketmagpie.layers import (
    SUBPIXEL_BITS,
    cached_layer,
    drawn_once_while_held,
    line_width,
    reached,
)
from pocketmagpie.layers import path as drawing
from pocketmagpie.layers.map_view import View, on_screen, wrapped

VERSION = 2
SUPERSAMPLING = 2
FADING_LAKE_HEIGHTS = (0.003, 0.008)
ON_THE_SEAM = 1e-6
SMALLEST_RING_PIXELS = 1.0
REGION_LINE_SHARE = 0.5
RING_PIN_HOLE = 0.6
LEG_PIECES = 64

Point = tuple[float, float]
Bgr = tuple[int, int, int]


class Ground(NamedTuple):
    water: Bgr | None
    land: Bgr | None
    border: Bgr | None
    border_line: float
    region_borders: bool
    highlights: tuple[tuple[int, Bgr], ...]


class Route(NamedTuple):
    points: tuple[Point, ...]
    colour: Bgr
    line: float
    dash: float
    gap: float
    start: drawing.End
    end: drawing.End
    head: float


class Pin(NamedTuple):
    point: Point
    size: float
    colour: Bgr
    ring: bool


class Scene(NamedTuple):
    ground: Ground
    routes: tuple[Route, ...]
    pins: tuple[Pin, ...]


class State(NamedTuple):
    view: View
    opacity: float
    highlights: tuple[float, ...]
    routes: tuple[tuple[float, float], ...]
    pins: tuple[bool, ...]


def arced(points: Sequence[Point], bend: float) -> tuple[Point, ...]:
    unwrapped = [points[0]]
    for x, y in points[1:]:
        before = unwrapped[-1][0]
        unwrapped.append((before + wrapped(x - before), y))
    found = [np.array([unwrapped[0]])]
    share = np.linspace(0, 1, LEG_PIECES + 1)[1:, None]
    for start, end in pairwise(np.array(unwrapped)):
        along = end - start
        across = np.array([-along[1], along[0]])
        if across[1] > 0 or (across[1] == 0 and across[0] > 0):
            across = -across
        control = (start + end) / 2 + across * bend
        leg = (
            (1 - share) ** 2 * start
            + 2 * (1 - share) * share * control
            + share**2 * end
        )
        found.append(leg)
    return tuple((float(x), float(y)) for x, y in np.vstack(found))


def _table(ground: Ground) -> np.ndarray:
    share = np.linspace(0, 1, 256)[:, None]
    water_solid = 0 if ground.water is None else 1
    land_solid = 0 if ground.land is None else 1
    water = (1 - share) * water_solid
    land = share * land_solid
    alpha = water + land
    colour = water * np.array(ground.water or (0, 0, 0), float) + land * np.array(
        ground.land or (0, 0, 0), float
    )
    colour = colour / np.maximum(alpha, 1e-9)
    table: np.ndarray = np.rint(np.hstack([colour, alpha * 255])).astype(np.uint8)
    return table[None]


def paint(image: np.ndarray, cover: np.ndarray, colour: Bgr, opacity: float) -> None:
    left, top, width, height = cv2.boundingRect(cover)
    if not width or opacity <= 0:
        return
    part = image[top : top + height, left : left + width]
    cover = cover[top : top + height, left : left + width]
    rows, columns = np.nonzero(cover)
    under = part[rows, columns].astype(np.float32)
    over = cover[rows, columns].astype(np.float32)[:, None] * (opacity / 255)
    kept = under[:, 3:] / 255 * (1 - over)
    alpha = over + kept
    mixed = (np.array(colour, np.float32) * over + under[:, :3] * kept) / np.maximum(
        alpha, 1e-9
    )
    part[rows, columns] = np.rint(np.hstack([mixed, alpha * 255])).astype(np.uint8)


class Frame:
    def __init__(self, land: maps.Land, view: View, size: tuple[int, int]) -> None:
        width, height = size
        self.land = land
        self.size = size
        self.scale = height / view.height
        self.left = view.x - width / 2 / self.scale
        self.right = view.x + width / 2 / self.scale
        self.top = view.y - view.height / 2
        self.bottom = view.y + view.height / 2
        longest = np.maximum(
            land.boxes[:, 2] - land.boxes[:, 0], land.boxes[:, 3] - land.boxes[:, 1]
        )
        self.longest_pixels = longest * self.scale
        self.level = land.level(
            max(
                number
                for number, tolerance in enumerate(maps.TOLERANCES)
                if tolerance * self.scale <= 0.5
            )
        )

    def visible(self, chosen: np.ndarray) -> list[tuple[int, int]]:
        west, north, east, south = self.land.boxes.T
        chosen = chosen & (self.longest_pixels >= SMALLEST_RING_PIXELS)
        chosen = chosen & (south >= self.top) & (north <= self.bottom)
        found = []
        for shift in range(math.floor(self.left) - 1, math.ceil(self.right) + 1):
            inside = chosen & (east + shift >= self.left) & (west + shift <= self.right)
            found += [(int(ring), shift) for ring in np.flatnonzero(inside)]
        return found

    def placed(self, points: np.ndarray, shift: int, sampling: int) -> np.ndarray:
        moved = points.astype(float) + (shift - self.left, -self.top)
        sampled = moved * (self.scale * sampling) - 0.5
        fixed: np.ndarray = np.rint(sampled * 2**SUBPIXEL_BITS).astype(np.int32)
        return fixed

    def fill(self, mask: np.ndarray, rings: list[tuple[int, int]], ink: int) -> None:
        polygons = self.land.polygons
        for _, same in groupby(rings, lambda each: (polygons[each[0]], each[1])):
            outline = [
                self.placed(self.level.ring(ring), shift, SUPERSAMPLING)
                for ring, shift in same
                if len(self.level.ring(ring))
            ]
            if outline:
                cv2.fillPoly(mask, outline, ink, cv2.LINE_8, SUBPIXEL_BITS)

    def blank(self) -> np.ndarray:
        width, height = self.size
        return np.zeros((height * SUPERSAMPLING, width * SUPERSAMPLING), np.uint8)

    def shrunk(self, mask: np.ndarray) -> np.ndarray:
        return cv2.resize(mask, self.size, interpolation=cv2.INTER_AREA)

    def fading_lakes(self) -> list[tuple[int, list[tuple[int, int]]]]:
        kinds, polygons = self.land.kinds, self.land.polygons
        lake = kinds == maps.LAKE
        whole = np.zeros(polygons.max(initial=0) + 1)
        np.maximum.at(whole, polygons[lake], self.longest_pixels[lake])
        first, last = (edge * self.size[1] for edge in FADING_LAKE_HEIGHTS)
        share = ((whole[polygons] - first) / (last - first)).clip(0, 1)
        inks = np.where(lake, np.rint(255 * share), 0).astype(int)
        rings = sorted(
            self.visible(inks > 0),
            key=lambda each: (inks[each[0]], polygons[each[0]], each[1]),
        )
        return [
            (int(ink), list(same))
            for ink, same in groupby(rings, lambda each: inks[each[0]])
        ]

    def stroke(
        self,
        mask: np.ndarray,
        rings: list[tuple[int, int]],
        line: float,
        share: float = 1,
    ) -> None:
        thickness, ink = line_width(line, self.size[1])
        lines = []
        for ring, shift in rings:
            points = self.level.ring(ring)
            if len(points) < 2:
                continue
            closed = self.land.kinds[ring] == maps.LAKE
            if closed:
                points = np.vstack([points, points[:1]])
            lines += [self.placed(piece, shift, 1) for piece in _off_the_edges(points)]
        cv2.polylines(
            mask,
            lines,
            False,
            round(255 * ink * share),
            thickness,
            cv2.LINE_AA,
            SUBPIXEL_BITS,
        )


SOUTH_EDGE = maps.mercator(0, -maps.MAX_LATITUDE)[1]
NORTH_EDGE = maps.mercator(0, maps.MAX_LATITUDE)[1]


def _off_the_edges(points: np.ndarray) -> list[np.ndarray]:
    near = ON_THE_SEAM
    x, y = points[:, 0], points[:, 1]
    on_an_edge = [x <= near, x >= 1 - near, y >= SOUTH_EDGE - near]
    on_an_edge.append(y <= NORTH_EDGE + near)
    cut = np.any([edge[1:] & edge[:-1] for edge in on_an_edge], axis=0)
    if not cut.any():
        return [points]
    ends = np.flatnonzero(cut) + 1
    return [piece for piece in np.split(points, ends) if len(piece) > 1]


def ground_picture(
    land: maps.Land,
    ground: Ground,
    view: View,
    highlights: tuple[float, ...],
    size: tuple[int, int],
) -> np.ndarray:
    frame = Frame(land, view, size)
    kinds = land.kinds
    mask = frame.blank()
    frame.fill(mask, frame.visible(kinds == maps.COUNTRY), 255)
    lakes = frame.fading_lakes()
    water = frame.blank()
    for ink, rings in lakes:
        frame.fill(water, rings, ink)
    mask = cv2.subtract(mask, water)
    share = frame.shrunk(mask)
    image = cv2.LUT(cv2.merge([share] * 4), _table(ground))
    for (shape, colour), opacity in zip(ground.highlights, highlights, strict=True):
        region = frame.blank()
        frame.fill(region, frame.visible(land.shapes == shape), 255)
        paint(image, frame.shrunk(cv2.bitwise_and(region, mask)), colour, opacity)
    if ground.border is None or not ground.border_line:
        return image
    if ground.region_borders:
        lines = np.zeros(share.shape, np.uint8)
        frame.stroke(
            lines,
            frame.visible(kinds == maps.REGION_LINE),
            ground.border_line * REGION_LINE_SHARE,
        )
        paint(image, lines, ground.border, 1)
    lines = np.zeros(share.shape, np.uint8)
    for ink, rings in lakes:
        frame.stroke(lines, rings, ground.border_line, ink / 255)
    frame.stroke(lines, frame.visible(kinds == maps.COUNTRY_LINE), ground.border_line)
    paint(image, lines, ground.border, 1)
    return image


def _draw_route(
    image: np.ndarray, route: Route, view: View, drawn: tuple[float, float]
) -> None:
    height, width = image.shape[:2]
    scale = height / view.height
    points = np.array(route.points)
    middle = (points[:, 0].min() + points[:, 0].max()) / 2
    nearest = view.x + wrapped(middle - view.x) - middle
    points = points - (view.x - width / 2 / scale, view.y - view.height / 2)
    reach = route.line * (route.head + 1)
    for world in (-1, 0, 1):
        on_screen = (points + (nearest + world, 0)) * scale
        outside = (on_screen.max(axis=0) < -reach) | (
            on_screen.min(axis=0) > (width + reach, height + reach)
        )
        if outside.any():
            continue
        form = drawing.Form(
            points=tuple(map(tuple, on_screen.tolist())),
            closing="open",
            smooth=False,
            start=route.start,
            end=route.end,
            head_in_lines=route.head,
            dash=route.dash,
            gap=route.gap,
            wobble=0,
            wobble_length=1,
            seed=0,
        )
        pose = drawing.Pose(0, 0, 1, 0, route.line, *drawn, 1, 0)
        paint(image, drawing.alpha(form, pose, (width, height)), route.colour, 1)


def _draw_pin(image: np.ndarray, pin: Pin, view: View) -> None:
    height, width = image.shape[:2]
    centre = np.array(on_screen(view, pin.point, (width, height)))
    rows, columns = reached(
        (centre - pin.size).tolist(), (centre + pin.size).tolist(), (width, height)
    )
    if rows.start == rows.stop or columns.start == columns.stop:
        return
    brush = drawing.Brush(
        np.array([columns.start, rows.start]),
        (columns.stop - columns.start, rows.stop - rows.start),
    )
    brush.disc(centre, pin.size)
    if pin.ring:
        brush.disc(centre, pin.size * RING_PIN_HOLE, ink=0)
    paint(image[rows, columns], brush.shrunk(), pin.colour, 1)


class Painter:
    def __init__(self, land: maps.Land, scene: Scene, size: tuple[int, int]) -> None:
        self.land = land
        self.scene = scene
        self.size = size
        self.ground: tuple[object, np.ndarray] | None = None

    def picture(self, state: State) -> np.ndarray:
        seen = state.view, state.highlights
        if self.ground is None or self.ground[0] != seen:
            made = ground_picture(
                self.land, self.scene.ground, state.view, state.highlights, self.size
            )
            self.ground = seen, made
        image = self.ground[1].copy()
        for route, drawn in zip(self.scene.routes, state.routes, strict=True):
            if drawn[0] < drawn[1]:
                _draw_route(image, route, state.view, drawn)
        for pin, shown in zip(self.scene.pins, state.pins, strict=True):
            if shown:
                _draw_pin(image, pin, state.view)
        if state.opacity < 1:
            image[..., 3] = cv2.convertScaleAbs(image[..., 3], alpha=state.opacity)
        return image


def layer(
    land: maps.Land,
    scene: Scene,
    states: list[State],
    size: tuple[int, int],
    fps: float,
    cache: Path,
) -> Path:
    painter = Painter(land, scene, size)
    return cached_layer(
        "map",
        [land.version, scene, states, size, fps, VERSION],
        drawn_once_while_held(states, painter.picture),
        size,
        fps,
        cache,
        "bgra",
    )
