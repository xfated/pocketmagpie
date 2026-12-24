import math
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Literal, NamedTuple

import cv2
import numpy as np

from pocketmagpie.layers import cached_layer
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers.paper import Edge, Point, Rip, Side

VERSION = 1
SHADOW_SIZE = 0.02
TORN_LINE, TRAILING_EDGE = 20, 21
# A soft shadow shows no more at full size, and ffmpeg's rotate is slow on big frames.
SHADOW_SHRINK = 4

Part = Literal["under", "over", "whole"]
type Masks = tuple[np.ndarray, np.ndarray]


class Screen(NamedTuple):
    width: int
    height: int
    fps: float
    cache: Path


class Borders(NamedTuple):
    left: int = 0
    top: int = 0
    right: int = 0
    bottom: int = 0


class Look(NamedTuple):
    rim_colour: drawing.Bgr
    shadow: float


class Piece(NamedTuple):
    left: int
    top: int
    width: int
    height: int
    extended: Borders
    alpha: Path
    rim: Path | None
    shadow: Path | None
    margin: int
    fall: tuple[int, int]
    travel: Point
    pivot: Point
    turn: float

    @property
    def shadow_pixels(self) -> tuple[int, int]:
        return _shrunk(self.width, self.height, self.margin)


class _Shape(NamedTuple):
    edges: tuple[Edge, ...]
    part: Part
    box: tuple[int, int, int, int]
    outline: list[Point]
    way: Point
    pivot: Point
    turn_sign: int


def _even(length: float) -> int:
    return 2 * math.ceil(length / 2)


def _shrunk(width: int, height: int, margin: int) -> tuple[int, int]:
    return (
        math.ceil((width + 2 * margin) / SHADOW_SHRINK),
        math.ceil((height + 2 * margin) / SHADOW_SHRINK),
    )


def _underlap(rip: Rip) -> float:
    return drawing.FEATHER * rip.height + 2


def masks_of(
    rip: Rip, edges: tuple[Edge, ...], part: Part, box: tuple[int, int, int, int]
) -> Masks:
    left, top = box[:2]
    u, v = drawing.pixel_grid(*box)
    under = part == "under"
    outline = np.full(u.shape, np.inf, np.float32)
    face = np.full(u.shape, np.inf, np.float32)
    fibres = []
    outlines = []
    for edge in edges:
        torn = drawing.torn_along(rip, edge, u, v)
        if under:
            torn = torn._replace(inside=_underlap(rip) + torn.rim - torn.inside)
        outlines.append(torn.outline())
        np.minimum(outline, outlines[-1], out=outline)
        np.minimum(face, torn.face(), out=face)
        ink = np.zeros(u.shape, np.uint8)
        drawing.draw_fibres(
            ink,
            rip,
            edge,
            (-left, -top),
            outwards=not under,
            under_the_core=_underlap(rip) if under else None,
        )
        fibres.append(ink.astype(np.float32) / 255)
    alpha = drawing.coverage(outline)
    for number, hairs in enumerate(fibres):
        for other, beside in enumerate(outlines):
            if other != number:
                hairs *= drawing.coverage(beside)
        np.maximum(alpha, hairs, out=alpha)
    cored = rip.rim > 0 and part != "over"
    return alpha, drawing.rim_over(face, cored)


def levels_of(share: np.ndarray) -> np.ndarray:
    levels: np.ndarray = np.rint(share * 255).astype(np.uint8)
    return levels


def coloured(rip: Rip, colour: drawing.Bgr, rim: np.ndarray) -> np.ndarray:
    half = rim.shape[1] // 2, rim.shape[0] // 2
    shading = drawing.core_shading(rip, half)
    bgra = np.empty((*rim.shape, 4), np.uint8)
    for channel in range(3):
        bgra[..., channel] = np.clip(colour[channel] + shading, 0, 255)
    bgra[..., 3] = levels_of(rim)
    return bgra


def black_with(alpha: np.ndarray) -> np.ndarray:
    bgra = np.zeros((*alpha.shape, 4), np.uint8)
    bgra[..., 3] = alpha
    return bgra


def _still(
    screen: Screen,
    made_from: object,
    draw: Callable[[], np.ndarray],
    size: tuple[int, int],
    pixels: str,
) -> Path:
    return cached_layer(
        "tear",
        [made_from, size, screen.fps, VERSION],
        (draw().tobytes() for _ in range(1)),
        size,
        screen.fps,
        screen.cache,
        pixels,
    )


def _kept_side(
    polygon: list[Point], origin: Point, into: Point, least: float
) -> list[Point]:
    def depth(point: Point) -> float:
        return (
            (point[0] - origin[0]) * into[0] + (point[1] - origin[1]) * into[1] - least
        )

    kept = []
    for first, second in zip(polygon, polygon[1:] + polygon[:1], strict=True):
        here, there = depth(first), depth(second)
        if here >= 0:
            kept.append(first)
        if (here >= 0) != (there >= 0):
            share = here / (here - there)
            kept.append(
                (
                    first[0] + share * (second[0] - first[0]),
                    first[1] + share * (second[1] - first[1]),
                )
            )
    return kept


def _rectangle(left: float, top: float, width: float, height: float) -> list[Point]:
    right, bottom = left + width, top + height
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


def _end_of_the_line(screen: Screen, origin: Point, along: Point) -> Point:
    reaches = [
        ((side if step > 0 else 0) - start) / step
        for start, step, side in zip(
            origin, along, (screen.width, screen.height), strict=True
        )
        if abs(step) > 1e-6
    ]
    reach = max(0.0, min(reaches))
    return origin[0] + reach * along[0], origin[1] + reach * along[1]


def _halves(rip: Rip, screen: Screen, point: Point, angle: float) -> list[_Shape]:
    turn = math.radians(angle)
    along = (math.cos(turn), math.sin(turn))
    into = (-along[1], along[0])
    origin = (point[0] * screen.width, point[1] * screen.height)
    edge = Edge(origin, along, into, screen.width + screen.height, True, TORN_LINE)
    frame = _rectangle(0, 0, screen.width, screen.height)
    reach = drawing.reach_of_a_tear(rip) + _underlap(rip)
    pivot = _end_of_the_line(screen, origin, along)
    box = (0, 0, screen.width, screen.height)
    away = (-into[0], -into[1])
    halves: list[tuple[Part, Point, int]] = [("under", away, 1), ("over", into, -1)]
    return [
        _Shape(
            (edge,),
            part,
            box,
            _kept_side(frame, origin, way, -reach),
            way,
            pivot,
            turn_sign,
        )
        for part, way, turn_sign in halves
    ]


def _trailing_sides(way: Point) -> list[Side]:
    facing: dict[Side, float] = {
        "left": way[0],
        "right": -way[0],
        "top": way[1],
        "bottom": -way[1],
    }
    return [side for side, share in facing.items() if share > 1e-6]


def _whole(rip: Rip, screen: Screen, angle: float) -> _Shape:
    turn = math.radians(angle)
    way = (math.cos(turn), math.sin(turn))
    reach = _even(2 * drawing.reach_of_a_tear(rip) + 4)
    sides = _trailing_sides(way)
    extended = Borders(**dict.fromkeys(sides, reach))
    width, height = screen.width, screen.height
    lines: dict[Side, tuple[Point, Point, Point]] = {
        "left": ((-reach / 2, height / 2), (0.0, 1.0), (1.0, 0.0)),
        "right": ((width + reach / 2, height / 2), (0.0, 1.0), (-1.0, 0.0)),
        "top": ((width / 2, -reach / 2), (1.0, 0.0), (0.0, 1.0)),
        "bottom": ((width / 2, height + reach / 2), (1.0, 0.0), (0.0, -1.0)),
    }
    edges = tuple(
        Edge(*lines[side], max(width, height), True, TRAILING_EDGE + number)
        for number, side in enumerate(sides)
    )
    box = (
        -extended.left,
        -extended.top,
        width + extended.left + extended.right,
        height + extended.top + extended.bottom,
    )
    centre = (width / 2, height / 2)
    return _Shape(edges, "whole", box, _rectangle(*box), way, centre, 1)


def _turned(point: Point, pivot: Point, angle: float) -> Point:
    dx, dy = point[0] - pivot[0], point[1] - pivot[1]
    cos, sin = math.cos(angle), math.sin(angle)
    return pivot[0] + cos * dx - sin * dy, pivot[1] + sin * dx + cos * dy


def _travel(screen: Screen, shape: _Shape, turn: float, room: float) -> Point:
    way = shape.way
    frame = _rectangle(0, 0, screen.width, screen.height)
    turned = [_turned(point, shape.pivot, turn) for point in shape.outline]

    def along(axis: Point, point: Point) -> float:
        return point[0] * axis[0] + point[1] * axis[1]

    needed = []
    for axis in [(1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0), way]:
        rate = along(way, axis)
        if rate <= 1e-6:
            continue
        gap = max(along(axis, corner) for corner in frame) - min(
            along(axis, point) for point in turned
        )
        needed.append((gap + room + 2) / rate)
    far = min(needed)
    return far * way[0], far * way[1]


def _piece(
    rip: Rip,
    look: Look,
    screen: Screen,
    shape: _Shape,
    degrees: float,
) -> Piece:
    size = SHADOW_SIZE * rip.height
    margin = _even(drawing.shadow_room(size)) if look.shadow else 0
    fall_x, fall_y = drawing.shadow_fall(size)
    left, top, width, height = shape.box
    turn = math.radians(degrees) * shape.turn_sign
    extended = Borders(
        -left, -top, left + width - screen.width, top + height - screen.height
    )

    @cache
    def masks() -> Masks:
        return masks_of(rip, shape.edges, shape.part, shape.box)

    made_from = [rip, shape.edges, shape.part, shape.box]
    alpha = _still(
        screen,
        [made_from, "alpha"],
        lambda: levels_of(masks()[0]),
        (width, height),
        "gray",
    )
    rim = None
    if rip.rim and shape.part != "over":
        rim = _still(
            screen,
            [made_from, look.rim_colour, "rim"],
            lambda: coloured(rip, look.rim_colour, masks()[1]),
            (width, height),
            "bgra",
        )
    shadow = None
    if look.shadow:
        small = _shrunk(width, height, margin)

        def shaded() -> np.ndarray:
            right, bottom = (
                side * SHADOW_SHRINK - length - margin
                for side, length in zip(small, (width, height), strict=True)
            )
            padded = np.pad(masks()[0], ((margin, bottom), (margin, right)))
            shrunk = cv2.resize(padded, small, interpolation=cv2.INTER_AREA)
            soft = drawing.shadow_of(shrunk, look.shadow, size / SHADOW_SHRINK)
            return black_with(soft)

        shadow = _still(
            screen, [made_from, look.shadow, margin, "shadow"], shaded, small, "bgra"
        )
    return Piece(
        left,
        top,
        width,
        height,
        extended,
        alpha,
        rim,
        shadow,
        margin,
        (round(fall_x), round(fall_y)),
        _travel(screen, shape, turn, margin),
        shape.pivot,
        turn,
    )


def pieces_lowest_first(
    rip: Rip,
    look: Look,
    screen: Screen,
    count: int,
    point: Point,
    angle: float,
    turn_degrees: float,
) -> list[Piece]:
    shapes = (
        [_whole(rip, screen, angle)]
        if count == 1
        else _halves(rip, screen, point, angle)
    )
    return [_piece(rip, look, screen, shape, turn_degrees) for shape in shapes]
