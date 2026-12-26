import math
from dataclasses import dataclass, field
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.layers import reached
from pocketmagpie.layers.planned import Picture, Plane, Share, smooth_step
from pocketmagpie.layers.strokes import BRUSH_MARKS, Stroke

BRISTLE_LENGTH, BRISTLE_WIDTH = 256, 48
HALF_SIZE_ABOVE = 40
SHADOW_REDUCTION = 4
GAPS_CLOSE = 0.6, 0.9


# Its channels are the cover, the height and the tint.
type Mark = Plane


class Patch(NamedTuple):
    where: tuple[slice, slice]
    cover: Plane
    height: Plane
    tint: Plane
    along: Plane


def brush_marks(chance: np.random.Generator) -> list[Mark]:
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
        return np.stack([cover, height, tint], axis=2).astype(np.float32)

    return [one() for _ in range(BRUSH_MARKS)]


def _along_and_across(stroke: Stroke, x: Plane, y: Plane) -> tuple[Plane, Plane]:
    points, radius = stroke.points, stroke.width / 2
    steps = np.diff(points, axis=0)
    lengths = np.hypot(steps[:, 0], steps[:, 1]) + 1e-6
    ways = steps / lengths[:, None]
    way_x, way_y = ways[:, 0, None], ways[:, 1, None]
    from_start_x = x - points[:-1, 0, None]
    from_start_y = y - points[:-1, 1, None]
    ahead = (from_start_y * way_y)[..., None] + (from_start_x * way_x)[:, None]
    beside = (from_start_y * way_x)[..., None] - (from_start_x * way_y)[:, None]
    first, last = np.zeros_like(lengths), lengths.copy()
    first[0] = -radius
    last[-1] += radius
    inside = np.maximum(ahead, first[:, None, None])
    np.minimum(inside, last[:, None, None], out=inside)
    ahead -= inside
    away = beside * beside + ahead * ahead
    shape = away.shape[1:]
    pixels = away[0].size
    closest = away.reshape(len(steps), pixels).argmin(axis=0) * pixels
    closest += np.arange(pixels)
    walked = radius + np.concatenate([[0], np.cumsum(lengths[:-1])])
    inside += walked.astype(np.float32)[:, None, None]
    along = inside.ravel()[closest] / (float(lengths.sum()) + 2 * radius)
    across = np.copysign(np.sqrt(away.ravel()[closest]), beside.ravel()[closest])
    return along.reshape(shape), across.reshape(shape) / radius


def _patch(stroke: Stroke, mark: Mark, size: tuple[int, int]) -> Patch | None:
    points, margin = stroke.points, stroke.width / 2 + 3
    low, high = points.min(axis=0) - margin, points.max(axis=0) + margin
    where = reached(low.tolist(), high.tolist(), size)
    (top, bottom), (left, right) = ((each.start, each.stop) for each in where)
    if left >= right or top >= bottom:
        return None
    skip = 2 if stroke.width > HALF_SIZE_ABOVE else 1
    along, across = _along_and_across(
        stroke,
        np.arange(left, right, skip, dtype=np.float32),
        np.arange(top, bottom, skip, dtype=np.float32),
    )
    from_x = np.asarray(along * (BRISTLE_LENGTH - 1), np.float32)
    from_y = np.asarray((across + 1) * (BRISTLE_WIDTH - 1) / 2, np.float32)
    drawn = np.asarray(cv2.remap(mark, from_x, from_y, cv2.INTER_LINEAR), np.float32)
    drawn[..., 0] *= np.abs(across) < 1
    if skip > 1:
        whole = right - left, bottom - top
        drawn, along = (
            np.asarray(cv2.resize(each, whole), np.float32) for each in (drawn, along)
        )
    return Patch(where, drawn[..., 0], drawn[..., 1], drawn[..., 2], along)


def _bounds(mask: NDArray[np.bool_]) -> tuple[slice, slice]:
    left, top, width, height = cv2.boundingRect(mask.view(np.uint8))
    return slice(top, top + height), slice(left, left + width)


@dataclass
class _Wet:
    stroke: Stroke
    patch: Patch
    reached: Share = 0.0


@dataclass
class Easel:
    strokes: list[Stroke]
    marks: list[Mark]
    size: tuple[int, int]
    colour: Picture
    cover: Picture = field(init=False)
    height: Picture = field(init=False)
    finest: Picture = field(init=False)
    wet: list[_Wet] = field(default_factory=list)
    begun: int = 0

    def __post_init__(self) -> None:
        width, height = self.size
        self.cover = np.zeros((height, width), np.uint8)
        self.height = np.zeros((height, width), np.uint8)
        self.finest = np.zeros((height, width), np.uint8)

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
        now = (patch.along >= wet.reached) & (patch.along < until) & (patch.cover != 0)
        wet.reached = reach
        part = _bounds(now)
        if part[0].start == part[0].stop:
            return
        fresh = patch.cover[part] * now[part]
        rows, columns = (
            slice(whole.start + within.start, whole.start + within.stop)
            for whole, within in zip(patch.where, part, strict=True)
        )
        where = rows, columns
        finest = self.finest[where]
        around_finer_work = finest <= stroke.fineness
        fresh = fresh * around_finer_work
        finest[fresh > 0.5] = stroke.fineness
        share = fresh[..., None]
        streaked = stroke.colour + patch.tint[part][..., None] * 20
        mixed = self.colour[where] * (1 - share) + streaked * share
        self.colour[where] = np.clip(mixed, 0, 255)
        self.cover[where] = np.maximum(self.cover[where], fresh * 255)
        thick = np.clip(patch.height[part] * stroke.thickness * 150, 0, 255)
        self.height[where] = self.height[where] * (1 - fresh) + thick * fresh

    def close_gaps(self, time: Share) -> None:
        begin, end = GAPS_CLOSE
        least = round(255 * min(max((time - begin) / (end - begin), 0), 1))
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
        height = self.size[1]
        small = [max(1, side // SHADOW_REDUCTION) for side in self.size]
        cover = cv2.resize(self.cover, small, interpolation=cv2.INTER_AREA)
        soft = cv2.GaussianBlur(cover, (0, 0), max(0.3, height / 768))
        fallen = np.array(
            [[1, 0, height * 0.0026], [0, 1, height * 0.0036]], np.float32
        )
        moved = cv2.warpAffine(cv2.resize(soft, self.size), fallen, self.size)
        return np.asarray(cv2.convertScaleAbs(moved, alpha=0.28 * relief), np.uint8)
