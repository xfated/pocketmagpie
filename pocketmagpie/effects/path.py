import math
from typing import Annotated

from pydantic import AfterValidator, Field, ValidationInfo

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    MotionFps,
    coloured_on_reel,
    covered_frames,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.keys import FLOAT_NOISE, TURN, UNIT, Key, Keyed, on_frames
from pocketmagpie.layers import path as drawing
from pocketmagpie.layers.path import Closing, End, Form, Pose
from pocketmagpie.order import Seed

LINE = Keyed(0, 0.5)
SHIFT = Keyed(-2, 2)
SCALE = Keyed(0, 10)
Moving = float | list[Key]
Position = Annotated[float, Field(ge=-0.5, le=1.5)]
Spot = Annotated[list[Position], Field(min_length=2, max_length=2)]


def _not_all_the_same(points: list[list[float]]) -> list[list[float]]:
    if all(point == points[0] for point in points):
        raise ValueError(
            "every point is the same, so there is no line. Fix: give at least two "
            "different points"
        )
    return points


def _enough_to_close(form: Closing, info: ValidationInfo) -> Closing:
    points = info.data.get("points")
    if form != "open" and points and len(points) < 3:
        raise ValueError(
            f"{form} needs at least 3 points. Fix: add a point, or use form open"
        )
    return form


def _only_on_an_open_path(end: End, info: ValidationInfo) -> End:
    form = info.data.get("form")
    if end != "none" and form in ("closed", "filled"):
        raise ValueError(
            f"a {form} path has no ends. Fix: leave {info.field_name} at none, or use "
            "form open"
        )
    return end


def _whole_when_filled(value: Moving, info: ValidationInfo) -> Moving:
    whole = 0 if info.field_name == "draw_from" else 1
    if info.data.get("form") == "filled" and value != whole:
        raise ValueError(
            f"{info.field_name} is not used with filled. Fix: leave draw_from at 0 and "
            "draw_to at 1, or use form closed"
        )
    return value


DrawnEnd = Annotated[End, AfterValidator(_only_on_an_open_path)]


def _wobble_numbers(
    on: Canvas, frames: list[int], wobble: float, every: float
) -> list[int]:
    if not wobble or not every:
        return [0 for _ in frames]
    first = covered_frames(on).start
    return [math.floor((n - first) / on.fps / every + FLOAT_NOISE) for n in frames]


def _poses(
    on: Canvas, moving: dict[str, Moving], frames: list[int], wobbles: list[int]
) -> list[Pose]:
    bounds = {
        "x": SHIFT,
        "y": SHIFT,
        "scale": SCALE,
        "rotation": TURN,
        "line": LINE,
        "draw_from": UNIT,
        "draw_to": UNIT,
        "opacity": UNIT,
    }
    at = {
        name: on_frames(value, on.fps, bounds[name]) for name, value in moving.items()
    }
    return [
        Pose(
            shift_x=at["x"](frame) * on.width,
            shift_y=at["y"](frame) * on.height,
            scale=at["scale"](frame),
            degrees=at["rotation"](frame),
            line=at["line"](frame) * on.height,
            draw_from=at["draw_from"](frame),
            draw_to=at["draw_to"](frame),
            opacity=at["opacity"](frame),
            wobble_number=wobble,
        )
        for frame, wobble in zip(frames, wobbles, strict=True)
    ]


@effect(
    examples=[
        {
            "points": [[0.2, 0.3], [0.5, 0.7], [0.8, 0.3]],
            "line": 0.03,
            "end": "arrow",
            "colour": "#ff3000",
        },
        {
            "points": [[0.1, 0.8], [0.35, 0.55], [0.6, 0.6], [0.85, 0.25]],
            "smooth": True,
            "line": 0.02,
            "dash": 0.06,
            "gap": 0.04,
            "end": "dot",
            "draw_to": [{"at": 0, "value": 0}, {"at": 0.5, "value": 1}],
            "colour": "white",
        },
        {
            "points": [[0.5, 0.2], [0.8, 0.5], [0.5, 0.8], [0.2, 0.5]],
            "form": "closed",
            "smooth": True,
            "line": 0.02,
            "wobble": 0.02,
            "wobble_length": 0.15,
            "wobble_every": 0.1,
            "motion_fps": 12,
            "colour": "#ffd400",
        },
    ]
)
def path(
    on: Canvas,
    points: Annotated[
        list[Spot],
        Field(
            min_length=2,
            max_length=100,
            description="[x, y] of each point the line goes through, in order, as "
            "parts of the frame's width and height. Below 0 or above 1 is off the "
            "frame.",
        ),
        AfterValidator(_not_all_the_same),
    ],
    form: Annotated[
        Closing,
        Field(
            description="open; closed, which joins the last point to the first; or "
            "filled, closed with the inside painted and no line drawn."
        ),
        AfterValidator(_enough_to_close),
    ] = "open",
    smooth: Annotated[
        bool,
        Field(description="A curve through every point, not straight pieces."),
    ] = False,
    line: Annotated[
        Moving, LINE, Field(description="Width of the line, part of the height.")
    ] = 0.006,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "white",
    opacity: Annotated[KeyedFraction, Field(description="0 is clear, 1 is solid.")] = 1,
    draw_from: Annotated[
        KeyedFraction,
        Field(
            description="Where what shows begins, as a part of the length: key it "
            "after draw_to to make the line run off."
        ),
        AfterValidator(_whole_when_filled),
    ] = 0,
    draw_to: Annotated[
        KeyedFraction,
        Field(
            description="Where what shows ends, as a part of the length: key it from "
            "0 to 1 to draw the line on."
        ),
        AfterValidator(_whole_when_filled),
    ] = 1,
    start: Annotated[
        DrawnEnd,
        Field(
            description="What sits on the start of the drawn part of an open path: "
            "none, arrow (pointing outwards), dot or bar (across the line)."
        ),
    ] = "none",
    end: Annotated[
        DrawnEnd,
        Field(description="The same as start, on the end of the drawn part."),
    ] = "none",
    head: Annotated[
        float,
        Field(ge=1, le=20, description="Size of an arrow, dot or bar, in line widths."),
    ] = 4,
    dash: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="Length of each dash, part of the height; 0 is a solid line. "
            "Dashes have square ends and stay in place as the line draws on.",
        ),
    ] = 0,
    gap: Annotated[
        float,
        Field(ge=0, le=1, description="Space between dashes, part of the height."),
    ] = 0,
    x: Annotated[
        Moving, SHIFT, Field(description="Shift to the right, part of the width.")
    ] = 0,
    y: Annotated[
        Moving, SHIFT, Field(description="Shift down, part of the height.")
    ] = 0,
    scale: Annotated[
        Moving,
        SCALE,
        Field(
            description="Size around the middle of the points; 1 is as given. The "
            "line keeps its width."
        ),
    ] = 1,
    rotation: Annotated[
        Moving,
        TURN,
        Field(description="Degrees, clockwise, around the middle of the points."),
    ] = 0,
    wobble: Annotated[
        float,
        Field(
            ge=0,
            le=0.1,
            description="How far the line strays, like a hand-drawn one, part of the "
            "height.",
        ),
    ] = 0,
    wobble_length: Annotated[
        float,
        Field(
            ge=0.005,
            le=1,
            description="Distance along the line between bends of the wobble, part of "
            "the height.",
        ),
    ] = 0.05,
    wobble_every: Annotated[
        float,
        Field(
            ge=0,
            le=10,
            description="Seconds until the wobble takes a new shape; 0 keeps one.",
        ),
    ] = 0,
    seed: Seed = 0,
    motion_fps: MotionFps = 0,
) -> str:
    """A line through any points over the video, straight, curved, closed or filled, which can draw itself on, carry arrows, dots or bars, be dashed and wobble like a hand-drawn one: arrows, routes, circles round things, underlines and crosses."""
    if not shown_frames(on):
        return "null"
    drawn_form = Form(
        points=tuple((px * on.width, py * on.height) for px, py in points),
        closing=form,
        smooth=smooth,
        start=start,
        end=end,
        head_in_lines=head,
        dash=dash * on.height,
        gap=gap * on.height,
        wobble=wobble * on.height,
        wobble_length=wobble_length * on.height,
        seed=seed,
    )
    moving = {
        "x": x,
        "y": y,
        "scale": scale,
        "rotation": rotation,
        "line": line,
        "draw_from": draw_from,
        "draw_to": draw_to,
        "opacity": opacity,
    }
    frames = held_frames(on, motion_fps)
    wobbles = _wobble_numbers(on, frames, wobble, wobble_every)
    made = drawing.layer(
        drawn_form,
        _poses(on, moving, frames, wobbles),
        (on.width, on.height),
        on.fps,
        on.cache,
    )
    return layer_over_shot(on, made, "path", coloured_on_reel(colour, on.fps))
