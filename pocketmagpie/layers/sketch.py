import math
from dataclasses import dataclass, field
from typing import NamedTuple, Self

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import SUBPIXEL_BITS
from pocketmagpie.layers.strokes import Areas, Picture, Plane, Share, visits_in_turn

# Picked by eye on 1080x1920 travel footage. Lengths are pixels of the planned picture.
SHORTEST_LINE, LONG_LINE, MOST_LINES = 34, 90, 420
MOST_SEARCHED = 16
SEARCHED_BY, OUTLINED_FROM, OUTLINED_BY, SHADED_FROM = 0.32, 0.14, 0.78, 0.5
HATCH_APART, HATCH_ROWS_APART = 7.5, 30
HATCHES = [(0.30, -0.95), (0.55, -0.70), (0.78, -1.25)]
NEIGHBOURS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


class Line(NamedTuple):
    points: NDArray[np.float32]
    starts: Share
    lasts: Share
    width: float
    pressure: float


def _chains(edges: Picture) -> list[NDArray[np.float32]]:
    left = dict.fromkeys(map(tuple, np.argwhere(edges)[:, ::-1].tolist()))
    found = []

    def walked_from(at: tuple[int, int]) -> list[tuple[int, int]]:
        walk: list[tuple[int, int]] = []
        while True:
            x, y = at
            near = ((x + dx, y + dy) for dx, dy in NEIGHBOURS)
            onward = next((each for each in near if each in left), None)
            if onward is None:
                return walk
            del left[onward]
            walk.append(onward)
            at = onward

    while left:
        start, _ = left.popitem()
        chain = [*reversed(walked_from(start)), start, *walked_from(start)]
        if len(chain) >= SHORTEST_LINE:
            found.append(np.array(chain, np.float32))
    return sorted(found, key=len, reverse=True)[:MOST_LINES]


def _smoothed(points: NDArray[np.float32]) -> NDArray[np.float32]:
    reach = 4
    padded = np.pad(points, ((reach, reach), (0, 0)), "edge")
    even = np.ones(2 * reach + 1) / (2 * reach + 1)
    columns = [np.convolve(padded[:, axis], even, "valid") for axis in (0, 1)]
    return np.stack(columns, axis=1).astype(np.float32)


def _swayed(
    points: np.ndarray, by: float, chance: np.random.Generator
) -> NDArray[np.float32]:
    steps, sway = np.arange(len(points)), chance.uniform(0, 6, 2)
    hand = [np.sin(steps / 37 + sway[0]), np.cos(steps / 29 + sway[1])]
    return np.asarray(points + np.stack(hand, axis=1) * by, np.float32)


def _searching_lines(
    areas: Areas, loose: Share, chance: np.random.Generator
) -> list[Line]:
    """Straight, light and too long, tried more than once: where the big shapes go."""
    height, width = areas.names.shape
    sides = []
    for name in np.unique(areas.names).tolist():
        mask = (areas.names == name).astype(np.uint8)
        outlines, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
        largest = max(outlines, key=cv2.contourArea)
        corners = cv2.approxPolyDP(largest, 0.03 * height, True)[:, 0].astype(float)
        for start, end in zip(corners, np.roll(corners, -1, axis=0), strict=True):
            middle = (start + end) / 2
            on_the_border = (
                min(middle[0], width - middle[0]) < 0.03 * width
                or min(middle[1], height - middle[1]) < 0.03 * height
            )
            if not on_the_border and np.hypot(*(end - start)) > 0.09 * height:
                sides.append((start, end))
    chosen = chance.permutation(len(sides))[:MOST_SEARCHED].tolist()
    slots = visits_in_turn([1] * len(chosen), 0, SEARCHED_BY, chance)
    lines = []
    for number, (starts, _) in zip(chosen, slots, strict=True):
        start, end = sides[number]
        for again in range(1 + int(chance.integers(0, 3) * loose + 0.5)):
            over = chance.uniform(0.04, 0.22, 2)
            ends = [start - (end - start) * over[0], end + (end - start) * over[1]]
            missed = np.stack(ends) + chance.normal(0, 7 * loose, (2, 2))
            share = np.linspace(0, 1, 24)[:, None]
            points = missed[0] + (missed[1] - missed[0]) * share
            bow = np.sin(math.pi * share) * chance.normal(0, 5, 2)
            lines.append(
                Line(
                    (points + bow).astype(np.float32),
                    starts + 0.035 * again,
                    0.05,
                    0.8,
                    0.34 + 0.06 * again,
                )
            )
    return lines


def _outlines(
    picture: Picture, areas: Areas, loose: Share, chance: np.random.Generator
) -> list[Line]:
    calm = picture
    for _ in range(4):
        calm = np.asarray(cv2.bilateralFilter(calm, 9, 34, 7), np.uint8)
    edges = np.asarray(cv2.Canny(calm, 45, 120, L2gradient=True), np.uint8)
    chains = _chains(edges)
    # Long lines come first and small ones where the care is, but never quite in order.
    count = max(len(chains), 1)
    turns = []
    for number, chain in enumerate(chains):
        x, y = chain[len(chain) // 2].astype(int).tolist()
        turn = number / count + 0.3 * float(areas.care[y, x])
        turns.append(turn + float(chance.uniform(0, 0.35)))
    order = np.argsort(turns).tolist()
    work = [len(chains[number]) for number in order]
    slots = visits_in_turn(work, OUTLINED_FROM, OUTLINED_BY, chance)
    lines = []
    for number, (starts, _) in zip(order, slots, strict=True):
        points = _smoothed(chains[number])
        long = len(points) > LONG_LINE
        if long and chance.random() < 0.55 * loose:
            missed = _swayed(points, 5, chance) + chance.normal(0, 4, 2)
            lines.append(Line(missed.astype(np.float32), starts, 0.07, 0.8, 0.3))
        firm = 0.73 if long else 0.37
        lines.append(
            Line(
                _swayed(points, 0.9, chance),
                starts + (0.05 if long else 0),
                0.08 if long else 0.04,
                1.5 if long else 0.8,
                firm * chance.uniform(0.75, 1.1),
            )
        )
    return lines


def _shading(
    picture: Picture,
    areas: Areas,
    light_pencil: bool,
    chance: np.random.Generator,
) -> list[Line]:
    height, width = areas.names.shape
    grey = cv2.GaussianBlur(cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY), (0, 0), 4.5)
    low, high = np.percentile(grey, (3, 92))
    light = np.clip((grey.astype(np.float32) - low) / max(high - low, 1), 0, 1)
    wanted = light if light_pencil else 1 - light
    names = chance.permutation(np.unique(areas.names)).tolist()
    slots = dict(
        zip(
            names,
            visits_in_turn([1] * len(names), SHADED_FROM, 0.95, chance),
            strict=True,
        )
    )
    slants = {name: chance.normal(0, 0.22) for name in names}
    bent = np.linspace(-1, 1, 7)[:, None]
    lines = []
    for number, (least, angle) in enumerate(HATCHES):
        for top in np.arange(0, height, HATCH_ROWS_APART):
            for left in np.arange(0, width, HATCH_APART):
                middle = np.array([left, top]) + chance.normal(0, 2.4, 2)
                x = min(max(int(middle[0]), 0), width - 1)
                y = min(max(int(middle[1]), 0), height - 1)
                if wanted[y, x] < least + chance.normal(0, 0.06):
                    continue
                name = int(areas.names[y, x])
                slant = angle + slants[name] + chance.normal(0, 0.05)
                along = np.array([math.cos(slant), math.sin(slant)])
                beside = np.array([-along[1], along[0]])
                length, bow = chance.uniform(13, 33), chance.normal(0, 1.6)
                points = middle + bent * length * along + (1 - bent**2) * bow * beside
                starts, lasts = slots[name]
                turn = 0.25 * number + 0.5 * left / width + 0.2 * chance.random()
                lines.append(
                    Line(
                        points.astype(np.float32),
                        float(starts + lasts * turn),
                        0.03,
                        0.8,
                        float(0.1 + 0.2 * wanted[y, x]),
                    )
                )
    return lines


@dataclass
class Sketch:
    lines: list[Line]
    size: tuple[int, int]
    tooth: Plane
    drawn: Picture = field(init=False)
    reached: list[int] = field(init=False)

    def __post_init__(self) -> None:
        self.drawn = np.zeros(self.size[::-1], np.uint8)
        self.reached = [0] * len(self.lines)

    @classmethod
    def of(
        cls,
        picture: Picture,
        areas: Areas,
        size: tuple[int, int],
        pencil: list[int],
        loose: Share,
        chance: np.random.Generator,
    ) -> Self:
        scale = size[1] / picture.shape[0]
        lines = _searching_lines(areas, loose, chance)
        lines += _outlines(picture, areas, loose, chance)
        lines += _shading(picture, areas, sum(pencil) > 3 * 127, chance)
        placed = [
            each._replace(points=each.points * scale, width=each.width * scale)
            for each in sorted(lines, key=lambda line: line.starts)
        ]
        grain = chance.normal(0, 1, size[::-1]).astype(np.float32)
        rough = 2 * cv2.GaussianBlur(grain, (0, 0), 0.65 * scale)
        rough = cv2.add(rough, 4 * cv2.GaussianBlur(grain, (0, 0), 1.75 * scale))
        tooth = np.asarray(rough / max(float(rough.std()), 1e-6), np.float32)
        return cls(placed, size, tooth)

    def draw_until(self, time: Share) -> None:
        for number, line in enumerate(self.lines):
            if line.starts > time:
                break
            last = len(line.points) - 1
            share = min((time - line.starts) / line.lasts, 1.0)
            reach = last if time >= 1 else min(1 + int(share * last), last)
            if reach > self.reached[number]:
                self._draw(line, self.reached[number], reach)
                self.reached[number] = reach

    def _draw(self, line: Line, first: int, last: int) -> None:
        points = line.points[first : last + 1]
        margin = math.ceil(line.width) + 2
        low = np.maximum(np.floor(points.min(axis=0)) - margin, 0).astype(int)
        high = np.ceil(points.max(axis=0)) + margin
        high = np.minimum(high, self.size).astype(int)
        (left, top), (right, bottom) = low.tolist(), high.tolist()
        if left >= right or top >= bottom:
            return
        ink = np.zeros((bottom - top, right - left), np.uint8)
        cv2.polylines(
            ink,
            [np.round((points - low) * (1 << SUBPIXEL_BITS)).astype(np.int32)],
            False,
            round(line.pressure * 255 * min(1, line.width)),
            max(1, round(line.width)),
            cv2.LINE_AA,
            SUBPIXEL_BITS,
        )
        under = self.drawn[top:bottom, left:right]
        room = cv2.multiply(ink, 255 - under, scale=1 / 255)
        self.drawn[top:bottom, left:right] = cv2.add(under, room)

    def cover(self) -> Plane:
        caught = np.clip(0.78 + 0.28 * self.tooth, 0.15, 1.15)
        return np.asarray(np.minimum(self.drawn / 255 * caught, 1), np.float32)
