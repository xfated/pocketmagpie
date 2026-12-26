import math
from collections.abc import Iterator
from functools import cache, lru_cache
from pathlib import Path
from typing import Literal, NamedTuple, get_args

import cv2
import numpy as np

from pocketmagpie.layers import (
    SUBPIXEL_BITS,
    cached_layer,
    drawn_once_while_held,
    reached,
    unit,
)
from pocketmagpie.layers import crumple as creases
from pocketmagpie.layers.noise import fade

VERSION = 1

type Bgr = tuple[int, int, int]
type Point = tuple[float, float]

# Lengths are parts of the frame's height, so a draft and a final tear alike. Picked by
# eye on 1080x1920 stills, until an edge read as torn paper rather than as a wave.
DEPTH = 0.028
LONGEST_BEND = 0.22
FINEST_BEND = 0.0016
PERSISTENCE = 0.82
RIM_LONGEST, RIM_FINEST = 0.11, 0.003
RIM_VARIES, RIM_LEAST, RIM_MOST = 1.7, 0.12, 2.4
JAG, JAG_CELL = 0.0015, 0.0038
FEATHER, FEATHER_LONGEST, FEATHER_FINEST = 0.005, 0.05, 0.002
FIBRE_GAP, FIBRE_LENGTH, LONGEST_FIBRE = 0.0012, 0.0024, 0.008
FIBRE_SPREAD_DEGREES, FIBRE_CURL_DEGREES = 80, 70
HAIR_HEIGHT = 1920
MOTTLE_CELLS, MOTTLE_LEVELS = (0.0025, 0.011), (7.0, 5.0)
CORE_MOTTLE_LEVELS = 13.0
GRAIN_CELL, GRAIN_FIBRE, GRAIN_LEVELS = 0.0068, 0.008, 30.0
SHADOW_DARKNESS = 0.9
SHADOW_FALL = (0.25, 0.55)
WIDEST_SHARP_BLUR = 6.0

OFFSET, RIM, JAGGED, FACE_JAGGED, FIBRE, MOTTLE, GRAIN, FEATHERED = range(8)
Side = Literal["left", "right", "top", "bottom"]
SIDES: tuple[Side, ...] = get_args(Side)


class Rip(NamedTuple):
    height: int
    rough: float
    detail: float
    rim: float
    seed: int


class Edge(NamedTuple):
    origin: Point
    along: Point
    into: Point
    half_length: float
    torn: bool
    number: int


class Sheet(NamedTuple):
    half_width: float
    half_height: float
    torn: frozenset[Side]
    hole: Point | None


class Look(NamedTuple):
    colour: Bgr
    rim_colour: Bgr
    grain: float
    shadow: float
    shadow_size: float


class Pose(NamedTuple):
    x: float
    y: float
    half_width: float
    half_height: float
    degrees: float
    opacity: float


def _hashed(rip: Rip, first: np.ndarray, second: np.ndarray, salt: int) -> np.ndarray:
    return unit(rip.seed, first.astype(np.int64), second.astype(np.int64), salt)


def _bends(
    rip: Rip, s: np.ndarray, longest: float, finest: float, gain: float, salt: int
) -> np.ndarray:
    total = np.zeros_like(s)
    weight, cell, octave = 1.0, longest * rip.height, 0
    while cell >= finest * rip.height and weight > 0:
        at = s / cell
        left = np.floor(at)
        part = at - left
        number = np.full(s.shape, octave)
        first = _hashed(rip, left, number, salt) * 2 - 1
        second = _hashed(rip, left + 1, number, salt) * 2 - 1
        total += weight * (
            first * part + (second * (part - 1) - first * part) * fade(part)
        )
        weight, cell, octave = weight * gain, cell / 2, octave + 1
    return 2 * total


def _value_noise(rip: Rip, u: np.ndarray, v: np.ndarray, salt: int) -> np.ndarray:
    left, top = np.floor(u).astype(int), np.floor(v).astype(int)
    columns = np.arange(left[0], left[-1] + 2)
    rows = np.arange(top[0], top[-1] + 2)
    lattice = _hashed(rip, *np.meshgrid(columns, rows), salt).astype(np.float32)
    lattice = lattice * 2 - 1
    across = fade(u - left).astype(np.float32)
    down = fade(v - top).astype(np.float32)[:, None]
    at_left = left - columns[0]
    wide = lattice[:, at_left] * (1 - across) + lattice[:, at_left + 1] * across
    at_top = top - rows[0]
    grid: np.ndarray = wide[at_top] * (1 - down) + wide[at_top + 1] * down
    return grid


def _jag(rip: Rip, du: np.ndarray, dv: np.ndarray, salt: int) -> np.ndarray:
    cell = max(1.0, JAG_CELL * rip.height)
    noise = _value_noise(rip, du[0] / cell, dv[:, 0] / cell, salt)
    jag: np.ndarray = JAG * rip.height * (0.3 + rip.detail) * noise
    return jag


def _offsets(rip: Rip, edge: Edge, s: np.ndarray) -> np.ndarray:
    gain = PERSISTENCE * rip.detail
    bends = _bends(rip, s, LONGEST_BEND, FINEST_BEND, gain, OFFSET * 100 + edge.number)
    offsets: np.ndarray = DEPTH * rip.rough * rip.height * bends
    return offsets


def _rim_widths(rip: Rip, edge: Edge, s: np.ndarray) -> np.ndarray:
    bends = _bends(rip, s, RIM_LONGEST, RIM_FINEST, 0.7, RIM * 100 + edge.number)
    widths = np.clip(1 + RIM_VARIES * bends, RIM_LEAST, RIM_MOST)
    in_pixels: np.ndarray = rip.rim * rip.height * widths
    return in_pixels


def _feathering(rip: Rip, edge: Edge, s: np.ndarray) -> np.ndarray:
    bends = _bends(
        rip, s, FEATHER_LONGEST, FEATHER_FINEST, 0.7, FEATHERED * 100 + edge.number
    )
    softness: np.ndarray = 1 + FEATHER * rip.height * np.clip(bends, 0, 1)
    return softness


def reach_of_a_tear(rip: Rip) -> float:
    parts = 1.6 * DEPTH * rip.rough + RIM_MOST * rip.rim + LONGEST_FIBRE + 2 * JAG
    return parts * rip.height + 3


class Torn(NamedTuple):
    inside: np.ndarray
    rim: np.ndarray
    face_jag: np.ndarray
    softness: np.ndarray

    def outline(self) -> np.ndarray:
        softened: np.ndarray = self.inside / self.softness
        return softened

    def face(self) -> np.ndarray:
        within_the_rim: np.ndarray = self.inside - self.rim - self.face_jag
        return within_the_rim


def _box_around(near: np.ndarray) -> tuple[slice, slice]:
    rows, columns = (np.flatnonzero(near.any(axis=axis)) for axis in (1, 0))
    return slice(rows[0], rows[-1] + 1), slice(columns[0], columns[-1] + 1)


def _projected(du: np.ndarray, dv: np.ndarray, onto: Point) -> np.ndarray:
    if onto[0] == 0:
        return dv * onto[1]
    if onto[1] == 0:
        return du * onto[0]
    projected: np.ndarray = du * onto[0] + dv * onto[1]
    return projected


def _along_the_edge(edge: Edge, du: np.ndarray, dv: np.ndarray) -> np.ndarray:
    if edge.along[0] == 0:
        du, dv = du[:, :1], dv[:, :1]
    elif edge.along[1] == 0:
        du, dv = du[:1], dv[:1]
    return _projected(du, dv, edge.along)


def torn_along(rip: Rip, edge: Edge, u: np.ndarray, v: np.ndarray) -> Torn:
    du, dv = u - edge.origin[0], v - edge.origin[1]
    inside = _projected(du, dv, edge.into).astype(np.float32)
    rim = np.zeros_like(inside)
    face_jag = np.zeros_like(inside)
    softness = np.ones_like(inside)
    near = edge.torn & (np.abs(inside) < reach_of_a_tear(rip))
    if not near.any():
        return Torn(inside, rim, face_jag, softness)
    band = _box_around(near)
    at_the_tear = near[band]
    s = _along_the_edge(edge, du[band], dv[band])
    steps = np.arange(math.floor(s.min()) - 1, s.max() + 1.5, 0.5)

    def along(values: np.ndarray) -> np.ndarray:
        there: np.ndarray = np.interp(s, steps, values)
        return there

    def jag(salt: int) -> np.ndarray:
        return _jag(rip, du[band], dv[band], salt * 100 + edge.number)

    def change(plane: np.ndarray, to: np.ndarray) -> None:
        np.copyto(plane[band], to, where=at_the_tear, casting="same_kind")

    change(inside, inside[band] - along(_offsets(rip, edge, steps)))
    change(inside, inside[band] + jag(JAGGED))
    if rip.rim:
        change(rim, along(_rim_widths(rip, edge, steps)))
        change(face_jag, jag(FACE_JAGGED))
        change(softness, along(_feathering(rip, edge, steps)))
    return Torn(inside, rim, face_jag, softness)


def coverage(distance: np.ndarray) -> np.ndarray:
    return np.clip(distance + 0.5, 0, 1)


def rim_over(face: np.ndarray, cored: bool) -> np.ndarray:
    return 1 - coverage(face) if cored else np.zeros_like(face)


def _hair_thickness(height: int) -> int:
    return max(1, round(height / HAIR_HEIGHT))


def draw_fibres(
    ink: np.ndarray,
    rip: Rip,
    edge: Edge,
    centre: Point,
    *,
    outwards: bool = True,
    under_the_core: float | None = None,
) -> None:
    gap = FIBRE_GAP * rip.height
    count = int(edge.half_length / gap) + 1
    number = np.arange(-count, count)
    side = np.full(number.shape, edge.number)

    def chance(salt: int) -> np.ndarray:
        return _hashed(rip, number, side, FIBRE * 100 + salt)

    s = (number + chance(0)) * gap
    kept = np.abs(s) < edge.half_length
    offset = _offsets(rip, edge, s) if edge.torn else np.zeros_like(s)
    if under_the_core is not None:
        offset = offset + under_the_core + _rim_widths(rip, edge, s)
    sign = -1 if outwards else 1
    turn = np.radians((chance(1) * 2 - 1) * FIBRE_SPREAD_DEGREES)
    nx, ny = sign * edge.into[0], sign * edge.into[1]
    dx = nx * np.cos(turn) - ny * np.sin(turn)
    dy = ny * np.cos(turn) + nx * np.sin(turn)
    length = -np.log1p(-0.95 * chance(2)) * FIBRE_LENGTH * rip.height
    length = np.minimum(length, LONGEST_FIBRE * rip.height)
    strength = (60 + 150 * chance(3)) * min(1.0, rip.height / HAIR_HEIGHT)
    x = centre[0] + edge.origin[0] + s * edge.along[0] + offset * edge.into[0]
    y = centre[1] + edge.origin[1] + s * edge.along[1] + offset * edge.into[1]
    thickness = _hair_thickness(rip.height)
    curl = np.radians((chance(4) * 2 - 1) * FIBRE_CURL_DEGREES)
    bent_x = dx * np.cos(curl) - dy * np.sin(curl)
    bent_y = dy * np.cos(curl) + dx * np.sin(curl)
    starts = np.stack([x - dx, y - dy], axis=1)
    middles = np.stack([x + dx * length / 2, y + dy * length / 2], axis=1)
    ends = middles + np.stack([bent_x, bent_y], axis=1) * length[:, None] / 2
    hairs = np.stack([starts, middles, ends], axis=1) - 0.5
    hairs = np.rint(hairs * (1 << SUBPIXEL_BITS)).astype(np.int32)
    for index in np.flatnonzero(kept):
        cv2.polylines(
            ink,
            [hairs[index]],
            False,
            float(strength[index]),
            thickness,
            cv2.LINE_AA,
            SUBPIXEL_BITS,
        )


def _sides(
    half_width: float, half_height: float, torn: frozenset[Side], first_number: int
) -> list[Edge]:
    placed = [
        ((-half_width, 0.0), (0.0, 1.0), (1.0, 0.0), half_height),
        ((half_width, 0.0), (0.0, 1.0), (-1.0, 0.0), half_height),
        ((0.0, -half_height), (1.0, 0.0), (0.0, 1.0), half_width),
        ((0.0, half_height), (1.0, 0.0), (0.0, -1.0), half_width),
    ]
    return [
        Edge(origin, along, into, length, name in torn, first_number + number)
        for number, (name, (origin, along, into, length)) in enumerate(
            zip(SIDES, placed, strict=True)
        )
    ]


class Cut(NamedTuple):
    alpha: np.ndarray
    rim: np.ndarray


def pixel_grid(
    left: int, top: int, width: int, height: int
) -> tuple[np.ndarray, np.ndarray]:
    u = np.arange(width, dtype=np.float32) + left + 0.5
    v = np.arange(height, dtype=np.float32) + top + 0.5
    across, down = np.meshgrid(u, v)
    return across, down


def cut_sheet(rip: Rip, sheet: Sheet, canvas: tuple[int, int]) -> Cut:
    u, v = pixel_grid(-canvas[0], -canvas[1], 2 * canvas[0], 2 * canvas[1])
    centre = (float(canvas[0]), float(canvas[1]))
    outline = np.full(u.shape, np.inf, np.float32)
    face = np.full(u.shape, np.inf, np.float32)
    ink = np.zeros(u.shape, np.uint8)
    kept_by_straight_sides = np.ones(u.shape, np.float32)
    outer = _sides(sheet.half_width, sheet.half_height, sheet.torn, 0)
    for edge in outer:
        torn = torn_along(rip, edge, u, v)
        np.minimum(outline, torn.outline(), out=outline)
        if edge.torn:
            np.minimum(face, torn.face(), out=face)
            draw_fibres(ink, rip, edge, centre)
        else:
            kept_by_straight_sides *= coverage(torn.inside)
    if sheet.hole:
        hole = _sides(*sheet.hole, frozenset(SIDES), len(SIDES))
        opening = np.full(u.shape, np.inf, np.float32)
        grown = np.full(u.shape, np.inf, np.float32)
        for edge in hole:
            torn = torn_along(rip, edge, u, v)
            np.minimum(opening, torn.outline(), out=opening)
            np.minimum(grown, torn.inside + torn.rim + torn.face_jag, out=grown)
            draw_fibres(ink, rip, edge, centre, outwards=False)
        np.minimum(outline, -opening, out=outline)
        np.minimum(face, -grown, out=face)
    fibres = ink.astype(np.float32) / 255 * kept_by_straight_sides
    alpha = np.maximum(coverage(outline), fibres)
    return Cut(alpha, rim_over(face, rip.rim > 0))


def mottle(rip: Rip, canvas: tuple[int, int], cell: float, salt: int) -> np.ndarray:
    size = max(1.0, cell * rip.height)
    u, v = (np.arange(-half, half) / size + 0.5 / size for half in canvas)
    return _value_noise(rip, u, v, salt)


def _paper_fibres(rip: Rip, canvas: tuple[int, int]) -> np.ndarray:
    cell = GRAIN_CELL * rip.height
    drawn = np.full((2 * canvas[1], 2 * canvas[0]), 128, np.uint8)
    across, down = (math.ceil(half / cell) + 1 for half in canvas)
    lattice = np.meshgrid(np.arange(-across, across), np.arange(-down, down))
    columns, rows = (each.ravel() for each in lattice)
    x, y, turned, long, shade = (
        _hashed(rip, columns, rows, GRAIN * 100 + salt) for salt in range(5)
    )
    start = np.stack(
        [(columns + x) * cell + canvas[0], (rows + y) * cell + canvas[1]], axis=1
    )
    angle = turned * 2 * math.pi
    length = (0.3 + long) * GRAIN_FIBRE * rip.height
    end = start + length[:, None] * np.stack([np.cos(angle), np.sin(angle)], axis=1)
    fixed = 1 << SUBPIXEL_BITS
    thickness = _hair_thickness(rip.height)
    for first, last, level in zip(
        np.rint(start * fixed).astype(int).tolist(),
        np.rint(end * fixed).astype(int).tolist(),
        np.rint(128 + (shade - 0.6) * 2 * GRAIN_LEVELS).tolist(),
        strict=True,
    ):
        cv2.line(drawn, first, last, level, thickness, cv2.LINE_AA, SUBPIXEL_BITS)
    return drawn.astype(np.float32) - 128


def core_shading(rip: Rip, canvas: tuple[int, int]) -> np.ndarray:
    fine = mottle(rip, canvas, MOTTLE_CELLS[0], MOTTLE * 100 + 7)
    broad = mottle(rip, canvas, MOTTLE_CELLS[1], MOTTLE * 100 + 8)
    shading: np.ndarray = CORE_MOTTLE_LEVELS * (0.6 * fine + broad - 0.5)
    return shading


class Surface(NamedTuple):
    texture: np.ndarray
    shading: np.ndarray

    def middle(self, canvas: tuple[int, int]) -> "Surface":
        tall, wide = self.shading.shape
        left, top = wide // 2 - canvas[0], tall // 2 - canvas[1]
        box = slice(top, top + 2 * canvas[1]), slice(left, left + 2 * canvas[0])
        return Surface(self.texture[box], self.shading[box])


def _surface(
    rip: Rip, grain: float, crumple: float, canvas: tuple[int, int]
) -> Surface:
    texture = np.zeros((2 * canvas[1], 2 * canvas[0]), np.float32)
    if grain:
        for number, (cell, levels) in enumerate(
            zip(MOTTLE_CELLS, MOTTLE_LEVELS, strict=True)
        ):
            texture += levels * mottle(rip, canvas, cell, MOTTLE * 100 + number)
        texture += _paper_fibres(rip, canvas)
        texture *= grain
    if crumple:
        size = (2 * canvas[0], 2 * canvas[1])
        shaded = creases.shading(size, rip.height, rip.seed)
        texture += crumple * creases.LEVELS * shaded
    return Surface(texture, core_shading(rip, canvas))


def _painted(look: Look, cut: Cut, surface: Surface) -> np.ndarray:
    bgra = np.empty((*cut.alpha.shape, 4), np.uint8)
    for channel in range(3):
        face = look.colour[channel] + surface.texture
        core = look.rim_colour[channel] + surface.shading
        mixed = face + (core - face) * cut.rim
        bgra[..., channel] = np.clip(mixed, 0, 255) * cut.alpha + 0.5
    bgra[..., 3] = cut.alpha * 255 + 0.5
    return bgra


def blurred(alpha: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0:
        return alpha
    shrink = max(1, int(sigma / WIDEST_SHARP_BLUR))
    if shrink == 1:
        return cv2.GaussianBlur(alpha, (0, 0), sigma)
    height, width = alpha.shape
    small = cv2.resize(
        alpha,
        (max(1, width // shrink), max(1, height // shrink)),
        interpolation=cv2.INTER_AREA,
    )
    soft = cv2.GaussianBlur(small, (0, 0), sigma / shrink)
    return cv2.resize(soft, (width, height), interpolation=cv2.INTER_LINEAR)


def shadow_of(alpha: np.ndarray, strength: float, size: float) -> np.ndarray:
    soft = blurred(alpha.astype(np.float32), size / 2)
    shaded: np.ndarray = np.rint(soft * strength * SHADOW_DARKNESS * 255)
    return shaded.astype(np.uint8)


def shadow_fall(size: float) -> Point:
    return SHADOW_FALL[0] * size, SHADOW_FALL[1] * size


def shadow_room(size: float) -> int:
    return math.ceil(1.6 * size + max(shadow_fall(size)))


class Drawn(NamedTuple):
    paper: np.ndarray
    shadow: np.ndarray | None
    fall: Point


def _canvas(rip: Rip, look: Look, half: Point, farthest: float) -> tuple[int, int]:
    size = look.shadow_size * rip.height
    room = reach_of_a_tear(rip) + (shadow_room(size) if look.shadow else 0)
    across, down = (math.ceil(min(side + room, farthest)) for side in half)
    return across, down


def drawn_sheet(
    rip: Rip, look: Look, sheet: Sheet, farthest: float, surface: Surface
) -> Drawn:
    size = look.shadow_size * rip.height
    canvas = _canvas(rip, look, (sheet.half_width, sheet.half_height), farthest)
    cut = cut_sheet(rip, sheet, canvas)
    paper = _painted(look, cut, surface.middle(canvas))
    shadow = shadow_of(cut.alpha, look.shadow, size) if look.shadow else None
    return Drawn(paper, shadow, shadow_fall(size))


def _placed(
    still: np.ndarray, centre: Point, degrees: float, size: tuple[int, int]
) -> tuple[tuple[slice, slice], np.ndarray] | None:
    tall, wide = still.shape[:2]
    turn = math.radians(degrees)
    cos, sin = math.cos(turn), math.sin(turn)
    reach_x = (abs(cos) * wide + abs(sin) * tall) / 2 + 1
    reach_y = (abs(sin) * wide + abs(cos) * tall) / 2 + 1
    rows, columns = reached(
        (centre[0] - reach_x, centre[1] - reach_y),
        (centre[0] + reach_x, centre[1] + reach_y),
        size,
    )
    if rows.start == rows.stop or columns.start == columns.stop:
        return None
    off_x, off_y = 0.5 - wide / 2, 0.5 - tall / 2
    matrix = np.array(
        [
            [cos, -sin, centre[0] - 0.5 - columns.start + cos * off_x - sin * off_y],
            [sin, cos, centre[1] - 0.5 - rows.start + sin * off_x + cos * off_y],
        ]
    )
    moved = cv2.warpAffine(
        still,
        matrix,
        (columns.stop - columns.start, rows.stop - rows.start),
        flags=cv2.INTER_LINEAR,
    )
    return (rows, columns), moved


def frame_of(drawn: Drawn, pose: Pose, size: tuple[int, int]) -> np.ndarray:
    frame = np.zeros((size[1], size[0], 4), np.uint8)
    if min(pose.half_width, pose.half_height, pose.opacity) <= 0:
        return frame
    if drawn.shadow is not None:
        under = _placed(
            drawn.shadow,
            (pose.x + drawn.fall[0], pose.y + drawn.fall[1]),
            pose.degrees,
            size,
        )
        if under:
            where, shadow = under
            frame[(*where, 3)] = shadow
    over = _placed(drawn.paper, (pose.x, pose.y), pose.degrees, size)
    if over:
        where, paper = over
        below = frame[where][..., 3].astype(np.float32)
        above = paper[..., 3].astype(np.float32)
        total = above + below * (1 - above / 255)
        straight = 255 / np.maximum(total, 1)
        region = frame[where]
        for channel in range(3):
            region[..., channel] = np.minimum(paper[..., channel] * straight + 0.5, 255)
        region[..., 3] = total + 0.5
    if pose.opacity < 1:
        fainter = np.rint(np.arange(256) * pose.opacity).astype(np.uint8)
        frame[..., 3] = fainter[frame[..., 3]]
    return frame


def _farthest(pose: Pose, size: tuple[int, int]) -> float:
    return math.hypot(
        max(abs(pose.x), abs(size[0] - pose.x)),
        max(abs(pose.y), abs(size[1] - pose.y)),
    )


def _frames(
    rip: Rip,
    look: Look,
    torn: frozenset[Side],
    hole: Point | None,
    poses: list[Pose],
    size: tuple[int, int],
    crumple: float,
) -> Iterator[bytes]:
    farthest = max(map(_farthest, poses, [size] * len(poses)), default=0)

    @cache
    def largest_surface() -> Surface:
        largest = (
            max(pose.half_width for pose in poses),
            max(pose.half_height for pose in poses),
        )
        return _surface(rip, look.grain, crumple, _canvas(rip, look, largest, farthest))

    @lru_cache(maxsize=1)
    def drawn(sheet: Sheet) -> Drawn:
        return drawn_sheet(rip, look, sheet, farthest, largest_surface())

    def picture(pose: Pose) -> np.ndarray:
        opening = hole and (pose.half_width * hole[0], pose.half_height * hole[1])
        sheet = Sheet(pose.half_width, pose.half_height, torn, opening)
        return frame_of(drawn(sheet), pose, size)

    return drawn_once_while_held(poses, picture)


def layer(
    rip: Rip,
    look: Look,
    torn: frozenset[Side],
    hole: Point | None,
    poses: list[Pose],
    size: tuple[int, int],
    fps: float,
    cache: Path,
    crumple: float = 0,
) -> Path:
    made_from: list[object] = [rip, look, sorted(torn), hole, poses, size, fps, VERSION]
    if crumple:
        made_from.append(["crumple", crumple])
    return cached_layer(
        "paper",
        made_from,
        _frames(rip, look, torn, hole, poses, size, crumple),
        size,
        fps,
        cache,
        "bgra",
    )
