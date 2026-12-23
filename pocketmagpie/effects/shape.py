from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    LINE,
    POSITION,
    SIZE,
    Canvas,
    KeyedColour,
    KeyedFraction,
    MotionFps,
    Moving,
    coloured_on_reel,
    effect,
    held_frames,
    layer_over_shot,
    refuse_blur_of_held_pictures,
    shown_frames,
)
from pocketmagpie.keys import TURN, UNIT, on_frames
from pocketmagpie.layers import shape as drawing
from pocketmagpie.layers.shape import Anchor, Form, Pose

BOUNDS = {
    "x": POSITION,
    "y": POSITION,
    "width": SIZE,
    "height": SIZE,
    "rotation": TURN,
    "line": LINE,
    "sweep": UNIT,
    "opacity": UNIT,
}


def _poses(on: Canvas, moving: dict[str, Moving], frames: list[int]) -> list[Pose]:
    at = {
        name: on_frames(value, on.fps, BOUNDS[name]) for name, value in moving.items()
    }
    return [
        Pose(
            x=at["x"](frame) * on.width,
            y=at["y"](frame) * on.height,
            half_width=at["width"](frame) * on.height / 2,
            half_height=at["height"](frame) * on.height / 2,
            degrees=at["rotation"](frame),
            line=at["line"](frame) * on.height,
            sweep=at["sweep"](frame),
            opacity=at["opacity"](frame),
        )
        for frame in frames
    ]


@effect(
    examples=[
        {
            "shape": "ellipse",
            "width": 0.6,
            "height": 0.6,
            "fill": False,
            "line": 0.05,
            "sweep": 0.75,
            "colour": "#ff3000",
        },
        {
            "shape": "ellipse",
            "width": 0.3,
            "height": 0.3,
            "fill": False,
            "line": 0.03,
            "sweep": [{"at": 0, "value": 0}, {"at": 0.5, "value": 1}],
            "sweep_from": 180,
            "clockwise": False,
            "colour": "white",
        },
        {
            "x": 0.05,
            "y": 0.85,
            "anchor": "left",
            "width": 0.8,
            "height": 0.08,
            "corner": 0.02,
            "colour": "white",
        },
        {
            "shape": "ellipse",
            "width": 0.1,
            "height": 0.1,
            "softness": 0.05,
            "colour": "#ffd400",
        },
    ],
    draws=True,
)
def shape(
    on: Canvas,
    shape: Annotated[
        Literal["box", "ellipse"],
        Field(description="A box, or an ellipse that fits the same box."),
    ] = "box",
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "white",
    opacity: Annotated[KeyedFraction, Field(description="0 is clear, 1 is solid.")] = 1,
    x: Annotated[
        Moving,
        POSITION,
        Field(
            description="Where the anchor is, from the left edge, part of the width."
        ),
    ] = 0.5,
    y: Annotated[
        Moving,
        POSITION,
        Field(
            description="Where the anchor is, from the top edge, part of the height."
        ),
    ] = 0.5,
    anchor: Annotated[
        Anchor,
        Field(description="The point of the shape at x and y; it grows away from it."),
    ] = "middle",
    width: Annotated[
        Moving,
        SIZE,
        Field(
            description="Part of the frame's height, so a circle stays round in "
            "every format."
        ),
    ] = 0.2,
    height: Annotated[
        Moving, SIZE, Field(description="Part of the frame's height.")
    ] = 0.2,
    rotation: Annotated[
        Moving, TURN, Field(description="Degrees, clockwise, around the anchor.")
    ] = 0,
    corner: Annotated[
        float,
        Field(ge=0, le=1, description="Corner radius of a box, part of the height."),
    ] = 0,
    fill: Annotated[
        bool, Field(description="Fill the shape, or draw only its line.")
    ] = True,
    line: Annotated[
        Moving,
        LINE,
        Field(
            description="Width of the line inside the edge when fill is false, "
            "part of the height."
        ),
    ] = 0.02,
    sweep: Annotated[
        KeyedFraction,
        Field(
            description="The part that is drawn, from sweep_from: key it "
            "from 0 to 1 to draw a ring or a pie on."
        ),
    ] = 1,
    sweep_from: Annotated[
        float,
        Field(
            ge=-360,
            le=360,
            description="Where the sweep starts, degrees clockwise from the top: "
            "90 is the right.",
        ),
    ] = 0,
    clockwise: Annotated[
        bool, Field(description="The way the sweep goes: false is anticlockwise.")
    ] = True,
    softness: Annotated[
        float,
        Field(ge=0, le=0.2, description="Width of a soft edge, part of the height."),
    ] = 0,
    motion_fps: MotionFps = 0,
    motion_blur: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="Blurs the shape along its movement: the part of a frame "
            "that the shutter is open, 0.5 as on a film camera. Not with motion_fps.",
        ),
    ] = 0,
) -> str:
    """A box or an ellipse over the video, filled or as a line, whose place, size, turn and drawn part can move: bars, dots, rings and wipes."""
    refuse_blur_of_held_pictures(motion_blur, motion_fps)
    shown = shown_frames(on)
    if not shown:
        return "null"
    form = Form(
        shape,
        anchor,
        corner * on.height,
        fill,
        max(1.0, softness * on.height),
        sweep_from,
        clockwise,
    )
    moving = {
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "rotation": rotation,
        "line": line,
        "sweep": sweep,
        "opacity": opacity,
    }
    poses = _poses(on, moving, held_frames(on, motion_fps))
    size = (on.width, on.height)
    if motion_blur:
        made = drawing.blurred_layer(form, poses, motion_blur, size, on.fps, on.cache)
    else:
        made = drawing.layer(form, poses, size, on.fps, on.cache)
    return layer_over_shot(on, made, "shape", coloured_on_reel(colour, on.fps))
