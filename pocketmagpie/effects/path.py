import math
from typing import Annotated

from pydantic import AfterValidator, Field, ValidationInfo

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    LINE,
    Canvas,
    Fraction,
    KeyedColour,
    KeyedFraction,
    MotionFps,
    Moving,
    coloured_on_reel,
    covered_frames,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.keys import FLOAT_NOISE, TURN, UNIT, Keyed, on_frames
from pocketmagpie.layers import path as drawing
from pocketmagpie.layers.path import Closing, End, Form, Pose
from pocketmagpie.order import Seed

SHIFT = Keyed(-2, 2)
SCALE = Keyed(0, 10)
SHORTEST_DASH = 0.001
ON_ONE_LINE = 1e-9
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
    if form == "filled" and points and not _spans_an_area(points):
        raise ValueError(
            "filled needs 3 different points that are not on one line. Fix: move a "
            "point off the line, or use form open"
        )
    return form


def _spans_an_area(points: list[list[float]]) -> bool:
    (x, y), *others = points
    across, down = next(
        ((px - x, py - y) for px, py in others if (px, py) != (x, y)), (0, 0)
    )
    return any(
        abs(across * (py - y) - down * (px - x)) > ON_ONE_LINE for px, py in others
    )


def _long_enough_to_see(length: float, info: ValidationInfo) -> float:
    if 0 < length < SHORTEST_DASH:
        raise ValueError(
            f"{info.field_name} under {SHORTEST_DASH} is too small to draw. Fix: use that or "
            "more, or leave dash and gap at 0 for a solid line"
        )
    return length


def _paired_with_dash(gap: float, info: ValidationInfo) -> float:
    dash = info.data.get("dash")
    if dash is not None and bool(dash) != bool(gap):
        raise ValueError(
            "dash and gap go together. Fix: set both above 0, or leave both at 0"
        )
    return gap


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


def _on_a_solid_open_line(taper: float, info: ValidationInfo) -> float:
    form = info.data.get("form")
    if taper and form in ("closed", "filled"):
        raise ValueError(
            f"taper needs an open line with a tail to thin, and a {form} path has none. "
            "Fix: use form open, or leave taper out"
        )
    if taper and info.data.get("dash"):
        raise ValueError(
            "taper works on a solid line only. Fix: leave dash and gap at 0, or "
            "leave taper out"
        )
    return taper


DrawnEnd = Annotated[End, AfterValidator(_only_on_an_open_path)]
LineWidth = Annotated[
    Moving, LINE, Field(description="Width of the line, part of the height.")
]
LineColour = Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)]
Opacity = Annotated[KeyedFraction, Field(description="0 is clear, 1 is solid.")]
DrawFrom = Annotated[
    KeyedFraction,
    Field(
        description="Where what shows begins, as a part of the length: key it "
        "after draw_to to make the line run off."
    ),
]
DrawTo = Annotated[
    KeyedFraction,
    Field(
        description="Where what shows ends, as a part of the length: key it from "
        "0 to 1 to draw the line on."
    ),
]
Dash = Annotated[
    float,
    Field(
        ge=0,
        le=1,
        description="Length of each dash, part of the height; 0 is a solid line. "
        "Dashes have square ends and stay in place as the line draws on.",
    ),
    AfterValidator(_long_enough_to_see),
]
Gap = Annotated[
    float,
    Field(
        ge=0,
        le=1,
        description="Space between dashes, part of the height. Set it with dash.",
        validate_default=True,
    ),
    AfterValidator(_long_enough_to_see),
    AfterValidator(_paired_with_dash),
]
WOBBLE_RANGE = {"ge": 0, "le": 0.1}
WOBBLE_HELP = "How far the line strays, like a hand-drawn one, part of the height."
Wobble = Annotated[float, Field(**WOBBLE_RANGE, description=WOBBLE_HELP)]
ScaledWobble = Annotated[
    float,
    Field(
        **WOBBLE_RANGE,
        description=f"{WOBBLE_HELP} A scale below 1 shrinks it with the path.",
    ),
]
WobbleLength = Annotated[
    float,
    Field(
        ge=0.005,
        le=1,
        description="Distance along the line between bends of the wobble, part of "
        "the height.",
    ),
]
WobbleEvery = Annotated[
    float,
    Field(
        ge=0,
        le=10,
        description="Seconds until the wobble takes a new shape; 0 keeps one.",
    ),
]


def wobble_numbers(
    on: Canvas, frames: list[int], wobble: float, every: float
) -> list[int]:
    if not wobble or not every:
        return [0] * len(frames)
    first = covered_frames(on).start
    return [math.floor((n - first) / on.fps / every + FLOAT_NOISE) for n in frames]


def poses_of(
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
        {
            "points": [[-0.1, 0.7], [0.3, 0.35], [0.7, 0.45], [1.1, 0.2]],
            "smooth": True,
            "line": 0.012,
            "taper": 0.8,
            "glow": 0.02,
            "draw_from": [{"at": 0.2, "value": 0}, {"at": 1, "value": 1}],
            "draw_to": [{"at": 0, "value": 0}, {"at": 0.8, "value": 1}],
            "colour": "#fff2c0",
        },
    ],
    draws=True,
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
    line: LineWidth = 0.006,
    colour: LineColour = "white",
    opacity: Opacity = 1,
    draw_from: Annotated[DrawFrom, AfterValidator(_whole_when_filled)] = 0,
    draw_to: Annotated[DrawTo, AfterValidator(_whole_when_filled)] = 1,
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
    dash: Dash = 0,
    gap: Gap = 0,
    taper: Annotated[
        Fraction,
        Field(
            exclude_if=lambda taper: taper == 0,
            description="How much thinner the line is where the drawn part starts "
            "than where it ends, following draw_from and draw_to; 1 comes to a "
            "point. Arrows, dots and bars keep their size. Solid open lines only.",
        ),
        AfterValidator(_on_a_solid_open_line),
    ] = 0,
    glow: Annotated[
        float,
        Field(
            ge=0,
            le=0.2,
            exclude_if=lambda glow: glow == 0,
            description="How far a soft light in the line's colour reaches round "
            "it, part of the height; 0 is none.",
        ),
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
    wobble: ScaledWobble = 0,
    wobble_length: WobbleLength = 0.05,
    wobble_every: WobbleEvery = 0,
    seed: Seed = 0,
    motion_fps: MotionFps = 0,
) -> str:
    """A line through any points over the video, straight, curved, closed or filled, which can draw itself on, carry arrows, dots or bars, be dashed, taper, glow and wobble like a hand-drawn one: arrows, routes, circles round things, underlines, crosses and streaks of flying light."""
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
    wobbles = wobble_numbers(on, frames, wobble, wobble_every)
    made = drawing.layer(
        drawn_form,
        poses_of(on, moving, frames, wobbles),
        (on.width, on.height),
        on.fps,
        on.cache,
        drawing.Finish(taper, glow * on.height),
    )
    return layer_over_shot(on, made, "path", coloured_on_reel(colour, on.fps))
