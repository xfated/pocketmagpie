from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    POSITION,
    SIZE,
    Canvas,
    Colour,
    Fraction,
    KeyedFraction,
    MotionFps,
    Moving,
    RimColour,
    RimWidth,
    TornDepth,
    TornDetail,
    blue_green_red,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.keys import TURN, UNIT, on_frames
from pocketmagpie.layers import paper as drawing
from pocketmagpie.order import Seed
from pocketmagpie.state import State

PartOfSheet = Annotated[float, Field(gt=0, le=0.95)]
BOUNDS = {
    "x": POSITION,
    "y": POSITION,
    "width": SIZE,
    "height": SIZE,
    "rotation": TURN,
    "opacity": UNIT,
}


class Hole(State):
    width: PartOfSheet = Field(description="Part of the sheet's width.")
    height: PartOfSheet = Field(description="Part of the sheet's height.")


def _poses(
    on: Canvas, moving: dict[str, Moving], frames: list[int]
) -> list[drawing.Pose]:
    at = {
        name: on_frames(value, on.fps, BOUNDS[name]) for name, value in moving.items()
    }
    return [
        drawing.Pose(
            x=at["x"](frame) * on.width,
            y=at["y"](frame) * on.height,
            half_width=at["width"](frame) * on.height / 2,
            half_height=at["height"](frame) * on.height / 2,
            degrees=at["rotation"](frame),
            opacity=at["opacity"](frame),
        )
        for frame in frames
    ]


@effect(
    examples=[
        {"width": 0.46, "height": 0.34, "rotation": -4},
        {"y": 0.78, "width": 0.46, "height": 0.09, "torn": ["left", "right"]},
        {
            "width": 0.5,
            "height": 0.66,
            "rotation": 3,
            "hole": {"width": 0.76, "height": 0.76},
        },
    ],
    draws=True,
)
def paper(
    on: Canvas,
    colour: Annotated[Colour, Field(description="The face of the paper.")] = "#f4efe4",
    x: Annotated[
        Moving,
        POSITION,
        Field(
            description="Where the sheet's middle is, from the left edge, part of the "
            "width."
        ),
    ] = 0.5,
    y: Annotated[
        Moving,
        POSITION,
        Field(
            description="Where the sheet's middle is, from the top edge, part of the "
            "height."
        ),
    ] = 0.5,
    width: Annotated[
        Moving, SIZE, Field(description="Part of the frame's height, as in shape.")
    ] = 0.4,
    height: Annotated[
        Moving,
        SIZE,
        Field(
            description="Part of the frame's height. A keyed size uncovers more of "
            "the same edge; the tear does not stretch."
        ),
    ] = 0.3,
    rotation: Annotated[
        Moving, TURN, Field(description="Degrees, clockwise, around the middle.")
    ] = 0,
    opacity: Annotated[KeyedFraction, Field(description="0 is clear, 1 is solid.")] = 1,
    torn: Annotated[
        list[drawing.Side],
        Field(
            description="Which sides are torn, out of left, right, top and bottom; "
            "the others are cut straight."
        ),
    ] = ["left", "right", "top", "bottom"],  # noqa: B006
    rough: TornDepth = 0.5,
    detail: TornDetail = 0.7,
    seed: Seed = 0,
    rim: RimWidth = 0.008,
    rim_colour: RimColour = "white",
    grain: Annotated[
        Fraction, Field(description="Faint fibres in the face of the paper.")
    ] = 0.4,
    hole: Annotated[
        Hole | None,
        Field(
            description="{width, height} as parts of the sheet: an opening in its "
            "middle with torn edges, for the shot or an inset to show through."
        ),
    ] = None,
    shadow: Annotated[
        Fraction, Field(description="How dark the soft shadow under the sheet is.")
    ] = 0.6,
    shadow_size: Annotated[
        float,
        Field(
            ge=0,
            le=0.1,
            description="How far the shadow spreads, part of the height.",
        ),
    ] = 0.02,
    motion_fps: MotionFps = 0,
    crumple: Annotated[
        Fraction,
        Field(
            exclude_if=lambda crumple: crumple == 0,
            description="How crumpled the sheet is: flat facets and sharp creases on "
            "its face, lit from the upper left. 0 is smooth.",
        ),
    ] = 0,
) -> str:
    """A sheet of paper with torn edges over the video: a strip under words, a mount behind a picture, or with a hole a torn frame."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    moving = {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "rotation": rotation,
        "opacity": opacity,
    }
    poses = _poses(on, moving, held_frames(on, motion_fps))
    repeats = 0
    if len(set(poses)) == 1:
        repeats, poses = len(poses) - 1, poses[:1]
    made = drawing.layer(
        drawing.Rip(on.height, rough, detail, rim, seed),
        drawing.Look(
            blue_green_red(colour),
            blue_green_red(rim_colour),
            grain,
            shadow,
            shadow_size,
        ),
        frozenset(torn),
        None if hole is None else (hole.width, hole.height),
        poses,
        (on.width, on.height),
        on.fps,
        on.cache,
        crumple,
    )
    return layer_over_shot(on, made, "paper", repeats=repeats)
