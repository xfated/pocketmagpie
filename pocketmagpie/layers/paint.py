from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np

from pocketmagpie.effects.base import colour_channels
from pocketmagpie.insets import Paint
from pocketmagpie.layers import cached_layer, one_opencv_thread
from pocketmagpie.layers.drawing import Drawn, patchwork
from pocketmagpie.layers.easel import Easel, brush_marks
from pocketmagpie.layers.kinds import KINDS, TIERS, Scene, first_sketch
from pocketmagpie.layers.planned import Picture, Plane, Share, planned_picture
from pocketmagpie.layers.strokes import (
    TIERS as OIL_TIERS,
)
from pocketmagpie.layers.strokes import Style, along_the_shapes, areas_of, strokes_for
from pocketmagpie.layers.subject import subject_of

VERSION = 3
DARK_LINE, LIGHT_LINE = "#1f1f22", "#f7f4ec"
READ_AS_DARK_OVER_A_SHOT = "oil", "marker", "watercolour"
BRUSH_STARTS_IN_SKETCH = 0.7


def _line_colour(paint: Paint) -> list[int]:
    if paint.line:
        return colour_channels(paint.line)
    if paint.canvas:
        light = _brightness(colour_channels(paint.canvas)) < 128
    else:
        light = paint.kind not in READ_AS_DARK_OVER_A_SHOT
    return colour_channels(LIGHT_LINE if light else DARK_LINE)


def _brightness(colour: list[int]) -> float:
    return sum(colour) / 3


def _picture_in(still: Path) -> Picture:
    found = cv2.imread(str(still), cv2.IMREAD_COLOR_RGB)
    assert found is not None
    return np.asarray(found, np.uint8)


def layer(
    still: Path,
    paint: Paint,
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


class _Page:
    def __init__(self, size: tuple[int, int], canvas: list[int] | None) -> None:
        width, height = size
        self.colour = np.empty((height, width, 3), np.float32)
        self.colour[:] = canvas or [0, 0, 0]
        self.cover = np.full((height, width), float(canvas is not None), np.float32)

    def add(self, colour: np.ndarray, cover: Plane) -> None:
        shown = self.cover * (1 - cover)
        both = cover + shown
        total = colour * cover[..., None] + self.colour * shown[..., None]
        self.colour = np.asarray(total / np.maximum(both, 1e-6)[..., None], np.float32)
        self.cover = both

    def draw(self, drawn: Drawn, time: Share) -> None:
        there = np.clip((time - drawn.arrives) / drawn.settles, 0, 1)
        self.add(drawn.colour, np.minimum(drawn.cover, 1) * there)

    def paint(self, easel: Easel, relief: Share) -> None:
        self.add(np.zeros(3, np.float32), _share(easel.shadow(relief)))
        self.add(easel.lit(relief), _share(easel.cover))

    def rgba(self) -> bytes:
        whole = np.dstack([self.colour, self.cover * 255])
        return np.asarray(np.clip(whole + 0.5, 0, 255), np.uint8).tobytes()


def _share(plane: Picture) -> Plane:
    return np.asarray(plane / np.float32(255), np.float32)


def painted_frames(
    still: Path, frames: int, painted_by: int, paint: Paint
) -> Iterator[bytes]:
    picture = _picture_in(still)
    size = picture.shape[1], picture.shape[0]
    canvas = colour_channels(paint.canvas) if paint.canvas else None
    chance = np.random.default_rng(paint.seed)
    plan = planned_picture(picture)
    subject = subject_of(plan, paint.subject)
    line = _line_colour(paint)
    scene = Scene(
        plan,
        subject,
        along_the_shapes(plan),
        patchwork(areas_of(plan, chance), subject),
        size,
        paint.loose,
        TIERS[paint.tier],
        line,
        _brightness(line) > (_brightness(canvas) if canvas else 128),
        chance,
    )
    if paint.kind == "oil":
        with one_opencv_thread():
            yield from _in_oil(picture, scene, frames, painted_by, paint, canvas)
        return
    layers = KINDS[paint.kind](scene)
    ends = max(1.0, *(each.settles + 1 for each in layers))
    for number in range(frames):
        page = _Page(size, canvas)
        for each in layers:
            page.draw(each, min((number + 1) / painted_by, 1) * ends)
        yield page.rgba()


def _in_oil(
    picture: Picture,
    scene: Scene,
    frames: int,
    painted_by: int,
    paint: Paint,
    canvas: list[int] | None,
) -> Iterator[bytes]:
    height = scene.size[1]
    style = Style(paint.brush, paint.loose, OIL_TIERS[paint.tier])
    planned = strokes_for(
        scene.plan, scene.areas, scene.subject, scene.angles, style, scene.chance
    )
    scale = np.array(scene.size, np.float32) / scene.plan.shape[1::-1]
    strokes = [
        each._replace(
            points=np.asarray(each.points * scale, np.float32),
            width=each.width * float(scale[1]),
        )
        for each in planned
    ]
    own_colours = np.asarray(cv2.GaussianBlur(picture, (0, 0), height / 100), np.uint8)
    easel = Easel(strokes, brush_marks(scene.chance), scene.size, own_colours)
    sketch = first_sketch(scene) if paint.sketch else []
    brush_starts = BRUSH_STARTS_IN_SKETCH * paint.sketch
    for number in range(frames):
        time = min((number + 1) / painted_by, 1.0)
        page = _Page(scene.size, canvas)
        for each in sketch:
            page.draw(each, time / paint.sketch)
        if time > brush_starts:
            painted = (time - brush_starts) / (1 - brush_starts)
            easel.paint_until(painted)
            if paint.tier == "full":
                easel.close_gaps(painted)
            page.paint(easel, paint.relief)
        yield page.rgba()
