import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import cv2
import numpy as np

from pocketmagpie.effects.base import colour_channels
from pocketmagpie.layers import cached_layer
from pocketmagpie.layers.sketch import Sketch
from pocketmagpie.layers.strokes import (
    BRUSH_MARKS,
    PLAN_LINES,
    Picture,
    Plane,
    Share,
    Stroke,
    Style,
    areas_of,
    planned_picture,
    strokes_for,
)

if TYPE_CHECKING:
    from pocketmagpie.insets import Paint

VERSION = 1
BRISTLE_LENGTH, BRISTLE_WIDTH = 256, 48
HALF_SIZE_ABOVE = 40
SHADOW_REDUCTION = 4
GAPS_CLOSE = 0.6, 0.9


class Mark(NamedTuple):
    cover: Plane
    height: Plane
    tint: Plane


class Patch(NamedTuple):
    where: tuple[slice, slice]
    cover: Plane
    height: Plane
    tint: Plane
    along: Plane


def smooth_step(low: float, high: float, values: np.ndarray) -> Plane:
    risen = np.clip((values - low) / (high - low), 0, 1)
    return np.asarray(risen * risen * (3 - 2 * risen), np.float32)


def _brush_marks(chance: np.random.Generator) -> list[Mark]:
    across = np.linspace(-1, 1, BRISTLE_WIDTH, dtype=np.float32)[:, None]
    along = np.linspace(0, 1, BRISTLE_LENGTH, dtype=np.float32)[None]

    def one() -> Mark:
        hairs = chance.random((BRISTLE_WIDTH // 2, 1)).astype(np.float32)
        bristle = cv2.resize(hairs, (1, BRISTLE_WIDTH), interpolation=cv2.INTER_CUBIC)
        bristle = bristle.reshape(-1, 1)
        patches = chance.random((BRISTLE_WIDTH // 3, 7)).astype(np.float32)
        size = BRISTLE_LENGTH, BRISTLE_WIDTH
        load = cv2.resize(patches, size, interpolation=cv2.INTER_CUBIC)
        wave = np.sin(along * chance.uniform(4, 11) + chance.uniform(0, 6))
        side = smooth_step(0, 0.1, 0.93 + 0.07 * wave - 0.12 * load - np.abs(across))
        runs_dry = smooth_step(0.62, 1, along) * 1.15
        paint_left = 0.55 * bristle + 0.5 * load + 0.22 - runs_dry
        lands = along - 0.05 * across**2 - 0.11 * bristle * (0.4 + load)
        cover = (
            side * smooth_step(-0.12, 0.12, paint_left) * smooth_step(0, 0.05, lands)
        )
        ridge = (0.55 + 0.45 * bristle + 0.25 * load) * (1 + 0.35 * across**4)
        height = ridge * (1 + 0.5 * np.exp(-along * 14)) * (1 - 0.4 * along) * cover
        tint = np.repeat(bristle - 0.5, BRISTLE_LENGTH, axis=1)
        return Mark(*(np.asarray(each, np.float32) for each in (cover, height, tint)))

    return [one() for _ in range(BRUSH_MARKS)]


def _patch(stroke: Stroke, mark: Mark, size: tuple[int, int]) -> Patch | None:
    points, radius = stroke.points, stroke.width / 2
    low = np.maximum(np.floor(points.min(axis=0) - radius - 3), 0).astype(int)
    high = np.minimum(np.ceil(points.max(axis=0) + radius + 3), size).astype(int)
    (left, top), (right, bottom) = low.tolist(), high.tolist()
    if left >= right or top >= bottom:
        return None
    skip = 2 if stroke.width > HALF_SIZE_ABOVE else 1
    x, y = np.meshgrid(
        np.arange(left, right, skip, dtype=np.float32),
        np.arange(top, bottom, skip, dtype=np.float32),
    )
    steps = np.diff(points, axis=0)
    lengths = np.hypot(steps[:, 0], steps[:, 1]) + 1e-6
    total = float(lengths.sum()) + 2 * radius
    nearest = np.full(x.shape, np.inf, np.float32)
    along, across = np.zeros_like(x), np.zeros_like(x)
    walked = radius
    for number, (length, step) in enumerate(zip(lengths.tolist(), steps, strict=True)):
        (from_x, from_y), (to_x, to_y) = (
            points[number].tolist(),
            (step / length).tolist(),
        )
        ahead = (x - from_x) * to_x + (y - from_y) * to_y
        beside = (y - from_y) * to_x - (x - from_x) * to_y
        first = -radius if number == 0 else 0.0
        last = length + (radius if number == len(steps) - 1 else 0.0)
        inside = np.clip(ahead, first, last)
        away = beside * beside + (ahead - inside) ** 2
        closer = away < nearest
        nearest = np.where(closer, away, nearest)
        along = np.where(closer, (walked + inside) / total, along)
        signed = np.copysign(np.sqrt(away), beside) / radius
        across = np.where(closer, signed, across)
        walked += length
    from_x = np.asarray(along * (BRISTLE_LENGTH - 1), np.float32)
    from_y = np.asarray((across + 1) * (BRISTLE_WIDTH - 1) / 2, np.float32)
    planes = [cv2.remap(each, from_x, from_y, cv2.INTER_LINEAR) for each in mark]
    planes[0] = planes[0] * (np.abs(across) < 1)
    planes.append(along)
    if skip > 1:
        whole = right - left, bottom - top
        planes = [cv2.resize(each, whole) for each in planes]
    where = slice(top, bottom), slice(left, right)
    return Patch(where, *(np.asarray(each, np.float32) for each in planes))


@dataclass
class _Wet:
    stroke: Stroke
    patch: Patch
    reached: Share = 0.0


@dataclass
class Easel:
    """What is painted so far. Each frame adds only what the brushes covered since the last one."""

    strokes: list[Stroke]
    marks: list[Mark]
    size: tuple[int, int]
    colour: Picture
    cover: Picture = field(init=False)
    height: Picture = field(init=False)
    wet: list[_Wet] = field(default_factory=list)
    begun: int = 0

    def __post_init__(self) -> None:
        width, height = self.size
        self.cover = np.zeros((height, width), np.uint8)
        self.height = np.zeros((height, width), np.uint8)

    def paint_until(self, time: Share) -> None:
        while (
            self.begun < len(self.strokes) and self.strokes[self.begun].starts <= time
        ):
            stroke = self.strokes[self.begun]
            self.begun += 1
            patch = _patch(stroke, self.marks[stroke.mark], self.size)
            if patch:
                self.wet.append(_Wet(stroke, patch))
        for each in self.wet:
            self._carry_on(each, time)
        self.wet = [each for each in self.wet if each.reached < 1]

    def _carry_on(self, wet: _Wet, time: Share) -> None:
        stroke, patch = wet.stroke, wet.patch
        reach = min((time - stroke.starts) / stroke.lasts, 1.0)
        until = math.inf if reach >= 1 else reach
        fresh = patch.cover * ((patch.along >= wet.reached) & (patch.along < until))
        wet.reached = reach
        where = patch.where
        share = fresh[..., None]
        streaked = stroke.colour + patch.tint[..., None] * 20
        mixed = self.colour[where] * (1 - share) + streaked * share
        self.colour[where] = np.clip(mixed, 0, 255)
        self.cover[where] = np.maximum(self.cover[where], fresh * 255)
        thick = np.clip(patch.height * stroke.thickness * 150, 0, 255)
        self.height[where] = self.height[where] * (1 - fresh) + thick * fresh

    def close_gaps(self, time: Share) -> None:
        least = 255 * np.clip((time - GAPS_CLOSE[0]) / np.ptp(GAPS_CLOSE), 0, 1)
        self.cover = np.maximum(self.cover, np.uint8(least))

    def lit(self, relief: Share) -> Picture:
        if not relief:
            return self.colour
        smooth = cv2.GaussianBlur(self.height, (0, 0), 0.9 * self.size[1] / 1920 + 0.1)
        slope = cv2.addWeighted(
            cv2.Sobel(smooth, cv2.CV_16S, 1, 0),
            0.5,
            cv2.Sobel(smooth, cv2.CV_16S, 0, 1),
            0.6,
            0,
        )
        strength = 0.13 * relief
        light = cv2.convertScaleAbs(np.clip(slope, 0, 400), alpha=strength)
        shade = cv2.convertScaleAbs(np.clip(slope, -400, 0), alpha=strength)
        lighter = cv2.add(self.colour, cv2.merge([light] * 3))
        return np.asarray(cv2.subtract(lighter, cv2.merge([shade] * 3)), np.uint8)

    def shadow(self, relief: Share) -> Picture:
        width, height = self.size
        small = width // SHADOW_REDUCTION, height // SHADOW_REDUCTION
        cover = cv2.resize(self.cover, small, interpolation=cv2.INTER_AREA)
        soft = cv2.GaussianBlur(cover, (0, 0), max(0.3, height / 768))
        fallen = np.array(
            [[1, 0, height * 0.0026], [0, 1, height * 0.0036]], np.float32
        )
        moved = cv2.warpAffine(cv2.resize(soft, self.size), fallen, self.size)
        return np.asarray(cv2.convertScaleAbs(moved, alpha=0.28 * relief), np.uint8)


def _over(
    above: np.ndarray, above_cover: Plane, below: np.ndarray, below_cover: Plane
) -> tuple[Plane, Plane]:
    shown = below_cover * (1 - above_cover)
    cover = above_cover + shown
    total = above * above_cover[..., None] + below * shown[..., None]
    blended = total / np.maximum(cover, 1e-6)[..., None]
    return np.asarray(blended, np.float32), cover


def _share(plane: Picture) -> Plane:
    return plane.astype(np.float32) / 255


def _picture_in(still: Path) -> Picture:
    found = cv2.imread(str(still), cv2.IMREAD_COLOR_RGB)
    assert found is not None
    return np.asarray(found, np.uint8)


def layer(
    still: Path,
    paint: "Paint",
    size: tuple[int, int],
    frames: int,
    fps: float,
    cache: Path,
) -> Path:
    painted_by = max(1, frames - round(paint.hold * fps))
    settings = paint.model_dump(mode="json", exclude={"hold"})
    return cached_layer(
        "paint",
        [still.name, settings, size, frames, painted_by, fps, VERSION],
        painted_frames(still, frames, painted_by, paint),
        size,
        fps,
        cache,
        "rgba",
    )


def painted_frames(
    still: Path, frames: int, painted_by: int, paint: "Paint"
) -> Iterator[bytes]:
    picture = _picture_in(still)
    style = Style(paint.brush, paint.detail, paint.loose, paint.focus)
    pencil, sketched = colour_channels(paint.pencil), paint.sketch
    canvas = colour_channels(paint.canvas) if paint.canvas else None
    height, width = picture.shape[:2]
    size = width, height
    chance = np.random.default_rng(paint.seed)
    plan = planned_picture(picture)
    areas = areas_of(plan, style.focus, chance)
    scale = height / PLAN_LINES
    strokes = [
        each._replace(points=each.points * scale, width=each.width * scale)
        for each in strokes_for(plan, areas, style, chance)
    ]
    # Paint thins into the picture's own colours, never into black.
    under = np.asarray(cv2.GaussianBlur(picture, (0, 0), height / 100), np.uint8)
    easel = Easel(strokes, _brush_marks(chance), size, under)
    sketch = (
        Sketch.of(plan, areas, size, pencil, style.loose, chance) if sketched else None
    )
    ground = np.array(canvas or [0, 0, 0], np.float32)
    # The brush starts while the pencil is still shading.
    paint_starts = 0.6 * sketched
    for number in range(frames):
        time = min((number + 1) / painted_by, 1.0)
        below = np.broadcast_to(ground, (height, width, 3))
        cover = np.full((height, width), float(canvas is not None), np.float32)
        if sketch:
            sketch.draw_until(min(time / sketched, 1.0))
            colour = np.array(pencil, np.float32)
            below, cover = _over(colour, sketch.cover(), below, cover)
        if time > paint_starts:
            painted = (time - paint_starts) / (1 - paint_starts)
            easel.paint_until(painted)
            easel.close_gaps(painted)
            dark = np.zeros(3, np.float32)
            shadow = _share(easel.shadow(paint.relief))
            below, cover = _over(dark, shadow, below, cover)
            lit = easel.lit(paint.relief)
            below, cover = _over(lit, _share(easel.cover), below, cover)
        whole = np.dstack([below, cover * 255])
        yield np.asarray(np.clip(whole + 0.5, 0, 255), np.uint8).tobytes()
