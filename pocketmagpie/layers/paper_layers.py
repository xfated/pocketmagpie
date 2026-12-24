import math
from collections.abc import Iterator
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal, NamedTuple

import cv2
import numpy as np

from pocketmagpie.effects.base import held
from pocketmagpie.layers import (
    SUBPIXEL_BITS,
    cached_layer,
    crumple,
    drawn_once_while_held,
    reached,
    smooth,
)
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers.paper import Bgr, Point, Rip, coverage

VERSION = 2

type Shape = Literal["ragged", "star", "circle"]
type Pile = Literal["over", "behind"]
type Box = tuple[slice, slice]

# Picked by eye on 1080x1920 travel footage, against a sketch of the look at 1.6 s.
SHEETS_START_UNTIL = 0.7
POP, POP_FROM, OVERSHOOT = 0.22, 0.5, 1.7
POP_HOLDS_BACK = 1.5
EACH_LATER_OVER, EACH_LATER_BEHIND = 0.8, 1.42
OPENING_POPS_UNTIL, OPENING_FIRST = 0.35, 0.7
# Ends a held step of the default 10 a second before the opening, so the full sheet is seen.
FILLED_BY, FILL_TAKES = 0.65, 0.16
EDGE_DEPTH = 0.012
EDGE_LONGEST, EDGE_FINEST = 0.047, 0.0012
RIM_LONGEST, RIM_FINEST = 0.031, 0.004
RIM_VARIES, RIM_LEAST, RIM_MOST = 0.75, 0.25, 2.2
SHADOW_SIZE = 0.016
GRAIN_CELL, GRAIN_LEVELS = 0.0022, 5.0
NOISE_SCALES = 0.6, 1.15
NOISE_SHIFT = 0.37
RAGGED_CORNERS = 11

EDGE_SALT, RIM_SALT, GRAIN_SALT = 800, 820, 840
OPENING = 9


class Stack(NamedTuple):
    rip: Rip
    colours: tuple[Bgr, ...]
    rim_colour: Bgr
    shape: Shape
    point: Point
    size: float
    pile: Pile
    turn: float
    fills: bool
    crumple: float
    shadow: float


class Moment(NamedTuple):
    radii: tuple[float, ...]
    opening: float
    done: bool


class _Torn(NamedTuple):
    edge: np.ndarray
    rim_width: np.ndarray | float


def _vertices(shape: Shape, seed: int, number: int, turned: float) -> np.ndarray:
    chance = np.random.default_rng([seed % 2**32, number])
    if shape == "circle":
        angles = np.linspace(0, 2 * math.pi, 96, endpoint=False)
        radii = np.ones_like(angles)
    elif shape == "star":
        angles = np.arange(10) * math.pi / 5 - math.pi / 2
        radii = np.tile([1.0, 0.48], 5) * (1 + 0.05 * chance.uniform(-1, 1, 10))
    else:
        angles = np.linspace(0, 2 * math.pi, RAGGED_CORNERS, endpoint=False)
        angles += chance.uniform(-0.18, 0.18, RAGGED_CORNERS)
        angles += chance.uniform(0, 2 * math.pi)
        radii = 1 + 0.15 * chance.uniform(-1, 1, RAGGED_CORNERS)
    points = np.stack([np.cos(angles), np.sin(angles)], axis=1) * radii[:, None]
    if shape == "ragged":
        points[:, 1] *= 1.12
    cos, sin = math.cos(math.radians(turned)), math.sin(math.radians(turned))
    return np.asarray(points @ np.array([[cos, sin], [-sin, cos]]), float)


def _inscribed(vertices: np.ndarray) -> float:
    ends = np.roll(vertices, -1, axis=0)
    sides = ends - vertices
    along = np.clip(-(vertices * sides).sum(1) / (sides**2).sum(1), 0, 1)
    return float(np.linalg.norm(vertices + along[:, None] * sides, axis=1).min())


def _reach(rip: Rip) -> float:
    return (2 * EDGE_DEPTH * rip.rough + RIM_MOST * rip.rim) * rip.height + 4


def _outline(stack: Stack, number: int) -> np.ndarray:
    place = len(stack.colours) if number == OPENING else number
    return _vertices(stack.shape, stack.rip.seed, number, place * stack.turn)


def _covering_radius(stack: Stack, size: tuple[int, int], number: int) -> float:
    x, y = stack.point
    farthest = math.hypot(max(x, size[0] - x), max(y, size[1] - y))
    inscribed = _inscribed(_outline(stack, number))
    return (farthest + _reach(stack.rip)) / inscribed


def _sheet_radius(stack: Stack, number: int) -> float:
    grows = EACH_LATER_OVER if stack.pile == "over" else EACH_LATER_BEHIND
    radius: float = stack.size * stack.rip.height * grows**number
    return radius


def _popped(share: float) -> float:
    if share <= 0:
        return 0.0
    left = min(share, 1) ** POP_HOLDS_BACK - 1
    overshot = 1 + (OVERSHOOT + 1) * left**3 + OVERSHOOT * left**2
    scale: float = POP_FROM + (1 - POP_FROM) * overshot
    return scale


def _sheet_start(stack: Stack, number: int) -> float:
    count = len(stack.colours)
    if not stack.fills:
        return number * SHEETS_START_UNTIL / count
    last_start = FILLED_BY - FILL_TAKES - POP
    return number * last_start / max(count - 1, 1)


def _radius_at(stack: Stack, size: tuple[int, int], number: int, at: float) -> float:
    start = _sheet_start(stack, number)
    settled = _sheet_radius(stack, number)
    radius = settled * _popped((at - start) / POP)
    if not stack.fills or number < len(stack.colours) - 1:
        return radius
    rest = max(0.0, _covering_radius(stack, size, number) - settled)
    return radius + rest * float(smooth(start + POP, FILLED_BY, at))


def _moment(stack: Stack, size: tuple[int, int], at: float) -> Moment:
    count = len(stack.colours)
    if at >= 1:
        return Moment((0.0,) * count, 0.0, True)
    radii = tuple(_radius_at(stack, size, number, at) for number in range(count))
    share = (at - SHEETS_START_UNTIL) / (1 - SHEETS_START_UNTIL)
    opening = 0.0
    if share > 0:
        smallest = min(_sheet_radius(stack, number) for number in range(count))
        first = OPENING_FIRST * smallest
        rest = max(0.0, _covering_radius(stack, size, OPENING) - first)
        growing = max(0.0, share - OPENING_POPS_UNTIL) / (1 - OPENING_POPS_UNTIL)
        opening = first * _popped(share / OPENING_POPS_UNTIL) + rest * growing**2
    return Moment(radii, opening, False)


def moments(
    stack: Stack, size: tuple[int, int], frames: int, fps: float, motion_fps: int
) -> list[Moment]:
    last = max(frames - 1, 1)
    shown = held(range(frames), fps, motion_fps)
    return [_moment(stack, size, frame / last) for frame in shown]


def _fractal(
    rip: Rip, half: tuple[int, int], longest: float, finest: float, salt: int
) -> np.ndarray:
    gain = 0.35 + 0.35 * rip.detail
    total = np.zeros((2 * half[1], 2 * half[0]), np.float32)
    weight, cell, octave = 1.0, longest, 0
    while cell >= finest and cell * rip.height >= 1.5:
        total += weight * drawing.mottle(rip, half, cell, salt + octave)
        weight, cell, octave = weight * gain, cell / 2, octave + 1
    return total


class _Drawing:
    def __init__(self, stack: Stack, size: tuple[int, int]) -> None:
        self.stack = stack
        self.height = stack.rip.height
        self.shadow_size = SHADOW_SIZE * self.height
        self.margin = drawing.shadow_room(self.shadow_size)
        self.size = size
        self.canvas = size[0] + 2 * self.margin, size[1] + 2 * self.margin
        self.point = stack.point[0] + self.margin, stack.point[1] + self.margin
        self.edge_noise = _fractal(
            stack.rip, self.canvas, EDGE_LONGEST, EDGE_FINEST, EDGE_SALT
        )
        self._faces: dict[int, np.ndarray] = {}

    @property
    def half(self) -> tuple[int, int]:
        return (self.canvas[0] + 1) // 2, (self.canvas[1] + 1) // 2

    def _on_canvas(self, still: np.ndarray) -> np.ndarray:
        cut: np.ndarray = still[: self.canvas[1], : self.canvas[0]]
        return cut

    def _box(self, vertices: np.ndarray) -> Box:
        reach = _reach(self.stack.rip)
        low, high = vertices.min(axis=0) - reach, vertices.max(axis=0) + reach
        return reached(low.tolist(), high.tolist(), self.canvas)

    def _noise_at(
        self, still: np.ndarray, box: Box, number: int, scale: float
    ) -> np.ndarray:
        rows, columns = box
        shrink = 1 / min(max(scale, NOISE_SCALES[0]), NOISE_SCALES[1])
        shift = NOISE_SHIFT * self.height * number
        placed = np.array(
            [
                [
                    shrink,
                    0,
                    self.canvas[0] + (columns.start - self.point[0]) * shrink + shift,
                ],
                [
                    0,
                    shrink,
                    self.canvas[1] + (rows.start - self.point[1]) * shrink + shift,
                ],
            ]
        )
        moved: np.ndarray = cv2.warpAffine(
            still,
            placed,
            (columns.stop - columns.start, rows.stop - rows.start),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REFLECT_101,
        )
        return moved

    def torn(
        self, number: int, radius: float, settled: float
    ) -> tuple[Box, _Torn] | None:
        rip = self.stack.rip
        vertices = _outline(self.stack, number) * radius + self.point
        box = self._box(vertices)
        rows, columns = box
        if rows.start == rows.stop or columns.start == columns.stop:
            return None
        pad = math.ceil(_reach(rip))
        mask = np.zeros(
            (rows.stop - rows.start + 2 * pad, columns.stop - columns.start + 2 * pad),
            np.uint8,
        )
        placed = vertices - (columns.start - pad, rows.start - pad) - 0.5
        fixed = np.rint(placed * (1 << SUBPIXEL_BITS)).astype(np.int32)
        cv2.fillPoly(mask, [fixed], 255, cv2.LINE_8, SUBPIXEL_BITS)
        within = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
        without = cv2.distanceTransform(255 - mask, cv2.DIST_L2, 5)
        distance = np.where(mask > 0, within - 0.5, 0.5 - without)[pad:-pad, pad:-pad]
        noise = self._noise_at(self.edge_noise, box, number, radius / settled)
        edge = distance + EDGE_DEPTH * rip.rough * self.height * noise
        width: np.ndarray | float = 0.0
        if rip.rim:
            varied = self._noise_at(self.rim_noise, box, number, radius / settled)
            width = (
                rip.rim
                * self.height
                * np.clip(1 + RIM_VARIES * varied, RIM_LEAST, RIM_MOST)
            )
        return box, _Torn(edge, width)

    @cached_property
    def rim_noise(self) -> np.ndarray:
        return _fractal(self.stack.rip, self.canvas, RIM_LONGEST, RIM_FINEST, RIM_SALT)

    @cached_property
    def core(self) -> np.ndarray:
        shading = self._on_canvas(drawing.core_shading(self.stack.rip, self.half))
        colour = np.array(self.stack.rim_colour, np.float32)
        core: np.ndarray = np.clip(colour + shading[..., None], 0, 255)
        return core.astype(np.float32)

    def face(self, number: int) -> np.ndarray:
        if number not in self._faces:
            self._faces[number] = self._painted_face(number)
        return self._faces[number]

    def _painted_face(self, number: int) -> np.ndarray:
        rip = self.stack.rip
        texture = GRAIN_LEVELS * self._on_canvas(
            drawing.mottle(rip, self.half, GRAIN_CELL, GRAIN_SALT + number)
        )
        if self.stack.crumple:
            shaded = crumple.shading(self.canvas, self.height, rip.seed + number)
            texture = texture + self.stack.crumple * crumple.LEVELS * shaded
        colour = np.array(self.stack.colours[number], np.float32)
        return np.clip(colour + texture[..., None], 0, 255).astype(np.float32)

    def _cast(self, alpha: np.ndarray) -> np.ndarray:
        soft = drawing.shadow_of(alpha, self.stack.shadow, self.shadow_size)
        across, down = drawing.shadow_fall(self.shadow_size)
        moved = cv2.warpAffine(
            soft, np.array([[1, 0, across], [0, 1, down]]), self.canvas
        )
        return moved.astype(np.float32) / 255

    def _lowest_first(self) -> list[int]:
        numbers = list(range(len(self.stack.colours)))
        return numbers if self.stack.pile == "over" else numbers[::-1]

    def _piled(self, moment: Moment) -> tuple[np.ndarray, np.ndarray]:
        cover = np.zeros((self.canvas[1], self.canvas[0], 4), np.float32)
        paper = np.zeros(cover.shape[:2], np.float32)
        for number in self._lowest_first():
            radius = moment.radii[number]
            if not radius:
                continue
            found = self.torn(number, radius, _sheet_radius(self.stack, number))
            if not found:
                continue
            box, torn = found
            alpha = np.zeros_like(paper)
            alpha[box] = coverage(torn.edge)
            if self.stack.shadow:
                _lay_black(cover, self._cast(alpha))
            face = self.face(number)[box]
            if self.stack.rip.rim:
                inner = coverage(torn.edge - torn.rim_width)[..., None]
                core = self.core[box]
                face = core + (face - core) * inner
            _lay(cover[box], face, alpha[box])
            np.maximum(paper, alpha, out=paper)
        return cover, paper

    def _open(self, cover: np.ndarray, paper: np.ndarray, radius: float) -> None:
        found = self.torn(OPENING, radius, radius)
        if not found:
            return
        box, torn = found
        hole = coverage(torn.edge)
        ring = coverage(torn.edge + torn.rim_width) if self.stack.rip.rim else hole
        cover[box] *= (1 - ring)[..., None]
        cover[box][..., :3] += self.core[box] * (ring - hole)[..., None]
        cover[box][..., 3] += ring - hole
        if self.stack.shadow:
            paper[box] *= 1 - ring
            paper[box] += ring - hole
            inside = np.zeros_like(paper)
            inside[box] = hole
            _lay_black(cover, self._cast(paper) * inside)

    def cover(self, moment: Moment) -> np.ndarray:
        inner = (
            slice(self.margin, self.margin + self.size[1]),
            slice(self.margin, self.margin + self.size[0]),
        )
        if moment.done or not (any(moment.radii) or moment.opening):
            return np.zeros((self.size[1], self.size[0], 4), np.uint8)
        cover, paper = self._piled(moment)
        if moment.opening:
            self._open(cover, paper, moment.opening)
        premultiplied = cover[inner]
        alpha = premultiplied[..., 3:]
        straight = premultiplied[..., :3] / np.maximum(alpha, 1e-6)
        bgra = np.dstack([np.clip(straight, 0, 255), alpha * 255])
        return np.asarray(np.rint(bgra), np.uint8)

    def mask(self, moment: Moment) -> np.ndarray:
        shown = np.zeros((self.canvas[1], self.canvas[0]), np.uint8)
        if moment.done:
            shown[:] = 255
        elif moment.opening:
            found = self.torn(OPENING, moment.opening, moment.opening)
            if found:
                box, torn = found
                under_the_rim = coverage(torn.edge + 1)
                shown[box] = np.rint(under_the_rim * 255).astype(np.uint8)
        kept: np.ndarray = shown[
            self.margin : self.margin + self.size[1],
            self.margin : self.margin + self.size[0],
        ]
        return kept


def _lay(region: np.ndarray, colour: np.ndarray, alpha: np.ndarray) -> None:
    region *= (1 - alpha)[..., None]
    region[..., :3] += colour * alpha[..., None]
    region[..., 3] += alpha


def _lay_black(region: np.ndarray, alpha: np.ndarray) -> None:
    region *= (1 - alpha)[..., None]
    region[..., 3] += alpha


class Layers(NamedTuple):
    cover: Path
    mask: Path


def layers(
    stack: Stack,
    size: tuple[int, int],
    frames: int,
    fps: float,
    motion_fps: int,
    cache_folder: Path,
) -> Layers:
    shown = moments(stack, size, frames, fps, motion_fps)
    made_from = [stack, size, fps, shown, VERSION]

    @lru_cache(maxsize=1)
    def drawn() -> _Drawing:
        return _Drawing(stack, size)

    def saved(name: str, pixels: str, frames_of: Iterator[bytes]) -> Path:
        return cached_layer(name, made_from, frames_of, size, fps, cache_folder, pixels)

    return Layers(
        saved(
            "paper_layers-cover",
            "bgra",
            drawn_once_while_held(shown, lambda moment: drawn().cover(moment)),
        ),
        saved(
            "paper_layers-mask",
            "gray",
            drawn_once_while_held(shown, lambda moment: drawn().mask(moment)),
        ),
    )
