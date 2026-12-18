from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    KeyedFraction,
    colour_channels,
    covered_frames,
    effect,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Key, Keyed, on_frames
from pocketmagpie.layers import shape as drawing
from pocketmagpie.layers.shape import Anchor, Form, Pose

POSITION = Keyed(-0.5, 1.5)
SIZE = Keyed(0, 2)
TURN = Keyed(-360, 360)
LINE = Keyed(0, 0.5)
Moving = float | list[Key]


def _poses(on: Canvas, moving: dict[str, tuple[Moving, Keyed]]) -> list[Pose]:
    at = {
        name: on_frames(value, on.fps, bounds)
        for name, (value, bounds) in moving.items()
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
        for frame in covered_frames(on)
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
    ]
)
def shape(
    on: Canvas,
    shape: Annotated[
        Literal["box", "ellipse"],
        Field(description="A box, or an ellipse that fits the same box."),
    ] = "box",
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "white",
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
            description="The part that is drawn, clockwise from the top: key it "
            "from 0 to 1 to draw a ring or a pie on."
        ),
    ] = 1,
    softness: Annotated[
        float,
        Field(ge=0, le=0.2, description="Width of a soft edge, part of the height."),
    ] = 0,
) -> str:
    """A box or an ellipse over the video, filled or as a line, whose place, size, turn and drawn part can move: bars, dots, rings and wipes."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    form = Form(shape, anchor, corner * on.height, fill, max(1.0, softness * on.height))
    poses = _poses(
        on,
        {
            "x": (x, POSITION),
            "y": (y, POSITION),
            "width": (width, SIZE),
            "height": (height, SIZE),
            "rotation": (rotation, TURN),
            "line": (line, LINE),
            "sweep": (sweep, UNIT),
            "opacity": (opacity, UNIT),
        },
    )
    made = drawing.layer(form, poses, (on.width, on.height), on.fps, on.cache)
    covered = covered_frames(on)
    start, stop = shown.start - covered.start, shown.stop - covered.start
    red, green, blue = colour_channels(colour)
    source = (
        f"{colours.movie_filter(made)},trim=start_frame={start}:end_frame={stop}"
        f",format=gbrap,colorchannelmixer=aa=0:ar=1,lutrgb=r={red}:g={green}:b={blue}"
        f",{on_reel_time(on, shown)},{just_before_each_frame(on)}"
    )
    mix = "overlay=format=gbrp:eof_action=pass:repeatlast=0"
    return over_the_shot(source, "shape", mix)
