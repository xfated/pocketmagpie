import math
from collections.abc import Sequence
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers.drawing import Patchwork, noise
from pocketmagpie.layers.planned import PLAN_LINES, Picture, Plane, Share
from pocketmagpie.layers.subject import Subject

FLOW_REDUCTION = 2
AREA_REDUCTION = 12
AREAS = 11
BRUSH_MARKS = 24
STEP_IN_WIDTHS = 0.5
SMALLEST_BRUSH = 1.5
BARE_SHARE = 0.08


class Pass(NamedTuple):
    width: Share
    length_in_widths: float
    apart: float
    least_missing: float
    left_rough: float
    colour_reach: int
    starts: Share
    ends: Share
    lasts: Share
    colour_error: float
    thickness: float


# Picked by eye on 1080x1920 travel footage, until each stage looked painted by hand.
PASSES = [
    Pass(1.0, 5.0, 0.62, 0, 0, 40, 0.0, 0.36, 0.05, 15, 0.62),
    Pass(0.5, 5.8, 0.60, 12, 0.5, 28, 0.26, 0.64, 0.035, 6, 0.8),
    Pass(0.24, 6.8, 0.62, 13, 1.6, 26, 0.50, 0.82, 0.025, 2, 0.9),
    Pass(0.115, 7.5, 0.62, 14, 2.2, 26, 0.66, 0.91, 0.018, 0, 0.75),
    Pass(0.067, 6.6, 0.62, 17, 2.2, 26, 0.76, 0.94, 0.014, 0, 0.6),
]
ACCENTS, ACCENTS_START, ACCENT_CONTRAST = 34, 0.92, 12


class Tier(NamedTuple):
    passes: Sequence[int]
    reach: Share
    accents: int


TIERS = {
    "quick": Tier((1, 2, 3), 0.0, 0),
    "medium": Tier((0, 1, 2, 3), 0.3, ACCENTS // 2),
    "full": Tier((0, 1, 2, 3, 4), 1.0, ACCENTS),
}
LAST_AREA_STARTS = 0.5
SUBJECT_AGAIN = 0.74, 0.93


class Style(NamedTuple):
    brush: Share
    loose: Share
    tier: Tier


class Stroke(NamedTuple):
    points: NDArray[np.float32]
    width: float
    colour: NDArray[np.float32]
    starts: Share
    lasts: Share
    mark: int
    thickness: float
    fineness: int


class Visit(NamedTuple):
    starts: Share
    lasts: Share
    towards: tuple[float, float]


def _care_for(subject: Subject) -> Plane:
    return np.maximum(np.exp(-((subject.away / 0.3) ** 2)), subject.mask)


def along_the_shapes(picture: Picture) -> Plane:
    height, width = picture.shape[:2]
    small = cv2.resize(
        cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY),
        (width // FLOW_REDUCTION, height // FLOW_REDUCTION),
        interpolation=cv2.INTER_AREA,
    )
    grey = cv2.GaussianBlur(small, (0, 0), 1.2).astype(np.float32)
    x, y = cv2.Sobel(grey, cv2.CV_32F, 1, 0), cv2.Sobel(grey, cv2.CV_32F, 0, 1)
    twice_cos, twice_sin, strength = x * x - y * y, 2 * x * y, x * x + y * y
    cos, sin = np.zeros_like(grey), np.zeros_like(grey)
    for reach, weight in ((3, 1.0), (9, 0.25), (30, 0.06), (80, 0.02)):
        near = cv2.GaussianBlur(strength, (0, 0), reach) + 1
        cos += weight * cv2.GaussianBlur(twice_cos, (0, 0), reach) / near
        sin += weight * cv2.GaussianBlur(twice_sin, (0, 0), reach) / near
    angles = 0.5 * np.arctan2(sin, cos) + math.pi / 2
    whole = cv2.resize(angles, (width, height), interpolation=cv2.INTER_NEAREST)
    return np.asarray(whole, np.float32)


def areas_of(picture: Picture, chance: np.random.Generator) -> NDArray[np.int32]:
    height, width = picture.shape[:2]
    small = max(4, width // AREA_REDUCTION), max(4, height // AREA_REDUCTION)
    calm = cv2.GaussianBlur(picture, (0, 0), AREA_REDUCTION / 2)
    lab = cv2.cvtColor(cv2.resize(calm, small), cv2.COLOR_RGB2LAB).astype(np.float32)
    y, x = np.mgrid[0 : small[1], 0 : small[0]].astype(np.float32) / small[1]
    marked = np.dstack([lab, x * 130, y * 130]).reshape(-1, 5)
    # Starting labels of our own, because cv2's are drawn from its one global seed.
    middles = marked[chance.choice(len(marked), AREAS, replace=len(marked) < AREAS)]
    nearest = np.linalg.norm(marked[:, None] - middles[None], axis=2).argmin(axis=1)
    stop = (cv2.TERM_CRITERIA_MAX_ITER, 12, 0.0)
    begun = nearest.astype(np.int32)
    _, names, _ = cv2.kmeans(
        marked, AREAS, begun, stop, 1, cv2.KMEANS_USE_INITIAL_LABELS
    )
    tidy = cv2.medianBlur(names.reshape(small[1], small[0]).astype(np.uint8), 5)
    whole = cv2.resize(tidy, (width, height), interpolation=cv2.INTER_NEAREST)
    return np.asarray(whole, np.int32)


class _Guide(NamedTuple):
    colours: NDArray[np.int16]
    angles: Plane

    def colour_at(self, x: float, y: float) -> NDArray[np.int16]:
        height, width = self.colours.shape[:2]
        found: NDArray[np.int16] = self.colours[
            min(max(int(y), 0), height - 1), min(max(int(x), 0), width - 1)
        ]
        return found

    def direction_at(self, x: float, y: float) -> tuple[float, float]:
        height, width = self.angles.shape
        angle = self.angles[
            min(max(int(y), 0), height - 1), min(max(int(x), 0), width - 1)
        ]
        return math.cos(angle), math.sin(angle)


def _course(
    guide: _Guide, x: float, y: float, step: float, steps: int, reach: int, way: int
) -> NDArray[np.float32]:
    height, width = guide.colours.shape[:2]
    margin = 2 * step
    colour = guide.colour_at(x, y)
    points = [(x, y)]
    across, down = guide.direction_at(x, y)
    across, down = across * way, down * way
    for _ in range(steps):
        x, y = points[-1]
        to_x, to_y = guide.direction_at(x, y)
        if to_x * across + to_y * down < 0:
            to_x, to_y = -to_x, -to_y
        across, down = 0.55 * across + 0.45 * to_x, 0.55 * down + 0.45 * to_y
        length = math.hypot(across, down) or 1
        across, down = across / length, down / length
        x, y = x + across * step, y + down * step
        if not (-margin < x < width + margin and -margin < y < height + margin):
            break
        too_different = np.abs(guide.colour_at(x, y) - colour).max() > reach
        if len(points) > 2 and too_different:
            break
        points.append((x, y))
    if len(points) < 3:
        x, y = points[0]
        points = [(x + across * step * n, y + down * step * n) for n in (-1.2, 0, 1.2)]
    return np.array(points, np.float32)


def _kept_within(course: NDArray[np.float32], reached: Plane) -> NDArray[np.float32]:
    height, width = reached.shape
    x = np.clip(course[:, 0], 0, width - 1).astype(int)
    y = np.clip(course[:, 1], 0, height - 1).astype(int)
    outside = np.flatnonzero(reached[y, x] == 0)
    return course[: max(3, outside[0] + 1)] if len(outside) else course


def _softened(picture: Picture, width: float) -> Picture:
    return np.asarray(cv2.GaussianBlur(picture, (0, 0), max(width / 9, 0.8)), np.uint8)


def visits_in_turn(
    work: Sequence[float], starts: Share, ends: Share, chance: np.random.Generator
) -> list[tuple[Share, Share]]:
    """Bursts with pauses between them, a little into one another, in the order given."""
    lengths = [each**0.6 for each in work]
    usual = sum(lengths) / max(len(lengths), 1)
    at, slots = 0.0, []
    for length in lengths:
        slots.append((at, length))
        rests = chance.random() < 0.35
        at += length * (1.0 if rests else 0.7) + (0.45 * usual if rests else 0)
    whole = max((at + length for at, length in slots), default=1) or 1
    scale = (ends - starts) / whole
    return [(starts + at * scale, length * scale) for at, length in slots]


def _planned_visits(
    areas: Patchwork, reached: Plane, used: Pass, chance: np.random.Generator
) -> dict[tuple[int, int], Visit]:
    work = [float(reached[areas.names == name].sum()) ** 0.5 for name in areas.order]
    begins = (
        np.concatenate([[0], np.cumsum(work)[:-1]])
        / max(sum(work), 1)
        * LAST_AREA_STARTS
    )
    window = 1 - LAST_AREA_STARTS - 0.12
    visits = {}
    for name, begin in zip(areas.order, begins.tolist(), strict=True):
        for turn in range(2):
            late = float(chance.uniform(0, 0.05))
            starts = begin + window * used.starts + late
            lasts = window * (used.ends - used.starts)
            if turn and used.width < PASSES[2].width and name % 2:
                first, last = SUBJECT_AGAIN
                starts, lasts = first + late, last - first - late
            towards = chance.uniform(0, 2 * math.pi)
            way = math.cos(towards), math.sin(towards)
            visits[name, turn] = Visit(starts, lasts, way)
    return visits


def _starting_points(
    size: tuple[int, int],
    apart: float,
    missing: Plane | None,
    least: np.ndarray,
    chance: np.random.Generator,
) -> NDArray[np.float64]:
    width, height = size
    x, y = np.meshgrid(
        np.arange(apart / 2, width, apart), np.arange(apart / 2, height, apart)
    )
    x = np.clip(x + chance.uniform(-0.6, 0.6, x.shape) * apart, 0, width - 1).ravel()
    y = np.clip(y + chance.uniform(-0.6, 0.6, y.shape) * apart, 0, height - 1).ravel()
    points = np.stack([x, y], axis=1)
    if missing is None:
        return points
    at = y.astype(int), x.astype(int)
    enough = missing[at] >= least[at] * chance.uniform(0.7, 1.3, len(points))
    return np.asarray(points[enough], np.float64)


def _turns_within(
    points: NDArray[np.float64],
    names: NDArray[np.int32],
    areas: Patchwork,
    reached: Plane,
    used: Pass,
    chance: np.random.Generator,
) -> NDArray[np.float64]:
    visits = _planned_visits(areas, reached, used, chance)
    again = chance.integers(0, 2, len(points))
    starts = np.zeros(len(points))
    for (name, turn), visit in visits.items():
        mine = np.flatnonzero((names == name) & (again == turn))
        if not len(mine):
            continue
        reach = points[mine] @ np.array(visit.towards)
        reach = (reach - reach.min()) / max(float(np.ptp(reach)), 1)
        swept = 0.6 * reach + 0.4 * chance.random(len(mine))
        starts[mine] = visit.starts + visit.lasts * swept
    return starts


class _RoughlySoFar(NamedTuple):
    colour: Picture
    bare: Picture

    def missing(self, soft: Picture, width: float) -> Plane:
        side = int(width) | 1
        away = cv2.blur(cv2.absdiff(soft, self.colour).max(axis=2), (side, side))
        bare = cv2.blur(self.bare, (side, side)) > BARE_SHARE * 255
        return np.where(bare, np.inf, away).astype(np.float32)

    def add(self, strokes: list[Stroke]) -> None:
        for each in strokes:
            before_running_dry = each.points[: max(2, round(len(each.points) * 0.8))]
            course = [np.round(before_running_dry).astype(np.int32)]
            thickness = max(1, round(each.width * 0.6))
            cv2.polylines(self.colour, course, False, each.colour.tolist(), thickness)
            cv2.polylines(self.bare, course, False, 0, thickness)


def _paint_pass(
    used: Pass,
    style: Style,
    soft: Picture,
    seen: _RoughlySoFar | None,
    angles: Plane,
    areas: Patchwork,
    care: Plane,
    reached: Plane,
    chance: np.random.Generator,
) -> list[Stroke]:
    height, across = areas.names.shape
    width = max(used.width * style.brush * PLAN_LINES, SMALLEST_BRUSH)
    missing = seen.missing(soft, width) if seen else None
    least = used.least_missing * (1 + style.loose * used.left_rough * (1 - care))
    points = _starting_points(
        (across, height), width * used.apart, missing, least, chance
    )
    if missing is None:
        points = points[chance.random(len(points)) >= 0.12 * style.loose]
    points = points[reached[points[:, 1].astype(int), points[:, 0].astype(int)] > 0]
    names = areas.names[points[:, 1].astype(int), points[:, 0].astype(int)]
    starts = _turns_within(points, names, areas, reached, used, chance)
    wrong = {
        name: chance.normal(0, used.colour_error * style.loose, 3)
        for name in areas.order
    }
    guide = _Guide(soft.astype(np.int16), angles)
    strokes = []
    for (x, y), start, name in zip(
        points.tolist(), starts.tolist(), names.tolist(), strict=True
    ):
        long = chance.uniform(0.35, 1) if chance.random() < 0.75 else 1.5
        course = _course(
            guide,
            x,
            y,
            width * STEP_IN_WIDTHS,
            max(3, int(long * used.length_in_widths / STEP_IN_WIDTHS)),
            used.colour_reach,
            1 if chance.random() < 0.5 else -1,
        )
        course = _kept_within(course, reached)
        uneven = chance.normal(0, 4.5) + chance.normal(0, 2, 3) + wrong[name]
        strokes.append(
            Stroke(
                course,
                width * chance.uniform(0.65, 1.2),
                np.clip(guide.colour_at(x, y) + uneven, 0, 255).astype(np.float32),
                start,
                used.lasts * (0.5 + 0.5 * long),
                int(chance.integers(BRUSH_MARKS)),
                used.thickness,
                PASSES.index(used),
            )
        )
    return sorted(strokes, key=lambda each: each.starts)


def _accents(
    picture: Picture,
    care: Plane,
    angles: Plane,
    style: Style,
    chance: np.random.Generator,
) -> list[Stroke]:
    grey = cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY).astype(np.float32)
    stands_out = cv2.GaussianBlur(grey, (0, 0), 1.5) - cv2.GaussianBlur(
        grey, (0, 0), 14
    )
    width = max(0.1 * style.brush * PLAN_LINES, SMALLEST_BRUSH)
    guide = _Guide(picture.astype(np.int16), angles)
    found = []
    accents = style.tier.accents
    for sign, count in ((1, accents * 2 // 3), (-1, accents // 3)):
        left = sign * stands_out * care**2
        for _ in range(count):
            _, most, _, (x, y) = cv2.minMaxLoc(left)
            if most <= 1:
                break
            cv2.circle(left, (x, y), round(PLAN_LINES * 0.035), 0, -1)
            colour = guide.colour_at(x, y) + sign * ACCENT_CONTRAST
            course = _course(guide, x, y, width, int(chance.integers(3, 7)), 40, 1)
            found.append(
                Stroke(
                    course,
                    width * chance.uniform(0.8, 1.5),
                    np.clip(colour, 0, 255).astype(np.float32),
                    0,
                    0.012,
                    int(chance.integers(BRUSH_MARKS)),
                    1.0,
                    len(PASSES),
                )
            )
    slots = visits_in_turn([1] * len(found), ACCENTS_START, 0.985, chance)
    shuffled = chance.permutation(len(found)).tolist()
    return [
        found[number]._replace(starts=starts)
        for number, (starts, _) in zip(shuffled, slots, strict=True)
    ]


def strokes_for(
    picture: Picture,
    areas: Patchwork,
    subject: Subject,
    angles: Plane,
    style: Style,
    chance: np.random.Generator,
) -> list[Stroke]:
    care = _care_for(subject)
    uneven = 0.05 * noise((picture.shape[1], picture.shape[0]), 80, chance)
    away = np.where(subject.mask > 0.5, 0, subject.away + uneven)
    found: list[Stroke] = []
    seen: _RoughlySoFar | None = None
    for number in style.tier.passes:
        used = PASSES[number]
        roughly = style.tier.reach * (1 if style.tier.reach >= 1 else 0.75**number)
        reached = np.asarray(away <= (roughly if roughly < 1 else np.inf), np.float32)
        soft = _softened(picture, used.width * style.brush * PLAN_LINES)
        strokes = _paint_pass(
            used, style, soft, seen, angles, areas, care, reached, chance
        )
        seen = seen or _RoughlySoFar(
            soft.copy(), np.full(picture.shape[:2], 255, np.uint8)
        )
        seen.add(strokes)
        found += strokes
    found += _accents(picture, care, angles, style, chance)
    if not found:
        return []
    first = min(each.starts for each in found)
    whole = max(each.starts + each.lasts for each in found) - first
    in_time = [
        each._replace(starts=(each.starts - first) / whole, lasts=each.lasts / whole)
        for each in found
    ]
    return sorted(in_time, key=lambda each: each.starts)
