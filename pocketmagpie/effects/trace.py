from typing import Annotated, Any

import cv2
import numpy as np
from pydantic import Discriminator, Field, Tag

from pocketmagpie.cutouts import cutout_inputs
from pocketmagpie.effects.base import (
    POINTED,
    STAND_IN_HALF_HEIGHT,
    STAND_IN_HALF_WIDTH,
    ZONE_OUTLINE,
    Canvas,
    MotionFps,
    Moving,
    ObjectInShot,
    coloured_on_reel,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.effects.path import (
    Dash,
    DrawFrom,
    DrawTo,
    Gap,
    Glow,
    LineColour,
    LineWidth,
    Opacity,
    Wobble,
    WobbleEvery,
    WobbleLength,
    poses_of,
    wobble_numbers,
)
from pocketmagpie.keys import Keyed, on_frames
from pocketmagpie.layers import trace as tracing
from pocketmagpie.layers.path import Form
from pocketmagpie.order import Seed
from pocketmagpie.pointed import PointedObject, ZoneOutline

OFFSET = Keyed(-0.1, 0.2)
STAND_IN_LINES = 480


def _zone_or_object(value: Any) -> str:
    zone = isinstance(value, ZoneOutline) or (
        isinstance(value, dict) and "zone" in value
    )
    return ZONE_OUTLINE if zone else POINTED


Around = Annotated[
    Annotated[PointedObject, Tag(POINTED)] | Annotated[ZoneOutline, Tag(ZONE_OUTLINE)],
    Discriminator(_zone_or_object),
]


def _ellipse_at(on: Canvas, around: PointedObject | ZoneOutline) -> ObjectInShot:
    width = round(STAND_IN_LINES * on.width / on.height)
    at = around.at if isinstance(around, PointedObject) else (0.5, 0.5)
    x, y = at
    matte = np.zeros((STAND_IN_LINES, width), np.uint8)
    centre = round(x * width), round(y * STAND_IN_LINES)
    axes = (
        round(STAND_IN_HALF_WIDTH * width),
        round(STAND_IN_HALF_HEIGHT * STAND_IN_LINES),
    )
    cv2.ellipse(matte, centre, axes, 0, 0, 360, 255, -1)
    return ObjectInShot(
        ["ellipse", at], (0, 0, on.width, on.height), lambda frame: matte
    )


@effect(
    version=2,
    draws=True,
    needs_reel_time=True,
    inputs=cutout_inputs,
    examples=[
        {"around": {"at": [0.5, 0.5]}, "line": 0.02, "colour": "white"},
        {
            "around": {"at": [0.5, 0.6]},
            "offset": 0.02,
            "line": 0.008,
            "draw_to": [{"at": 0, "value": 0}, {"at": 1, "value": 1}],
            "wobble": 0.004,
            "wobble_every": 0.25,
            "motion_fps": 12,
            "colour": "#ffd400",
        },
    ],
)
def trace(
    on: Canvas,
    around: Annotated[
        Around,
        Field(
            description="The object of the shot that the line goes round, by a point "
            "`at` on it, and what it is `of`. Its cut-out must be saved first with "
            "`pmag cutouts`; a render without it refuses and prints the command. Or "
            "{zone: 2}, the number of a zone of the shot (pmag edit zones): the line "
            "goes round what its shape or object picks, with no soft edge. A zone "
            "with a key alone has no outline."
        ),
    ],
    offset: Annotated[
        Moving,
        OFFSET,
        Field(
            description="How far outside the object's edge the line runs, part of "
            "the height; below 0 is inside."
        ),
    ] = 0,
    smooth: Annotated[
        float,
        Field(
            ge=0,
            le=0.05,
            description="Rounds off steps and small detail of the outline, part of "
            "the height.",
        ),
    ] = 0.0015,
    holes: Annotated[
        bool, Field(description="Also go round the holes in the object.")
    ] = False,
    begin: Annotated[
        tracing.Begin,
        Field(description="The side the line starts drawing from."),
    ] = "bottom",
    skyline: Annotated[
        bool,
        Field(
            exclude_if=lambda skyline: not skyline,
            description="Draw only the outline from the object's left end over its "
            "top to its right end, without its bottom edge. It starts on the left, "
            "or on the right with begin right.",
        ),
    ] = False,
    line: LineWidth = 0.003,
    colour: LineColour = "white",
    opacity: Opacity = 1,
    draw_from: DrawFrom = 0,
    draw_to: DrawTo = 1,
    dash: Dash = 0,
    gap: Gap = 0,
    glow: Glow = 0,
    wobble: Wobble = 0,
    wobble_length: WobbleLength = 0.05,
    wobble_every: WobbleEvery = 0,
    seed: Seed = 0,
    motion_fps: MotionFps = 0,
) -> str:
    """A line along the outline of a real object of the shot, cut out with `pmag cutouts`, which stays on it frame by frame and can draw itself on, be dashed, glow and wobble like a hand-drawn one: traced buildings, people and things, for an animated feel. It covers one shot."""
    if not shown_frames(on):
        return "null"
    found = on.objects(around) if on.objects else _ellipse_at(on, around)
    frames = held_frames(on, motion_fps)
    moving = {
        "x": 0,
        "y": 0,
        "scale": 1,
        "rotation": 0,
        "line": line,
        "draw_from": draw_from,
        "draw_to": draw_to,
        "opacity": opacity,
    }
    wobbles = wobble_numbers(on, frames, wobble, wobble_every)
    offset_at = on_frames(offset, on.fps, OFFSET)
    steps = [
        tracing.Step(frame, offset_at(frame), pose)
        for frame, pose in zip(
            frames, poses_of(on, moving, frames, wobbles), strict=True
        )
    ]
    form = Form(
        points=(),
        closing="closed",
        smooth=False,
        start="none",
        end="none",
        head_in_lines=0,
        dash=dash * on.height,
        gap=gap * on.height,
        wobble=wobble * on.height,
        wobble_length=wobble_length * on.height,
        seed=seed,
    )
    made = tracing.layer(
        found.matte,
        found.made_from,
        found.region,
        found.runs_off_the_frame,
        tracing.Traced(smooth, holes, begin, skyline),
        form,
        steps,
        (on.width, on.height),
        on.fps,
        on.cache,
        glow * on.height,
    )
    return layer_over_shot(on, made, "trace", coloured_on_reel(on, "trace", colour))
