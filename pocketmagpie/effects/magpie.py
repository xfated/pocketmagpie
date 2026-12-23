from collections.abc import Sequence
from typing import Annotated, Literal

import numpy as np
from pydantic import AfterValidator, Field, ValidationInfo

from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    MotionFps,
    Use,
    coloured_on_reel,
    covered_frames,
    effect,
    held_frames,
    layers_over_shot,
    shown_frames,
)
from pocketmagpie.layers import magpie as drawing
from pocketmagpie.layers.magpie_motion import MOVING, Action, Does, Point, bird_at
from pocketmagpie.presets import Presets

NAME = "magpie"
SHADOW_COLOUR = "#0c0e14"
SUBFRAMES = 4
SHUTTER_OF_A_FRAME = 0.55
STANDING_HEIGHTS_BEHIND_AND_BELOW: dict[Does, tuple[float, float]] = {
    "hop": (2, 0),
    "land": (8, -3),
    "fly": (12, 2),
}
HERE_STANDING_HEIGHTS = 3
HERE_LEAST_OF_HEIGHT = 0.1

Faces = Literal["right", "left"]
Follow = Literal["scene", "here", "none"]


def _only_when_moving(value: float | None, info: ValidationInfo) -> float | None:
    does = info.data.get("does")
    if value is not None and does is not None and does not in MOVING:
        raise ValueError(
            f"a magpie that {does}s stays where it is. Fix: leave {info.field_name} out"
        )
    return value


def _the_way_it_goes(faces: Faces | None, info: ValidationInfo) -> Faces | None:
    start, end = info.data.get("from_x"), info.data.get("x")
    if faces is None or start is None or end is None or start == end:
        return faces
    way = "right" if end > start else "left"
    if faces != way:
        raise ValueError(
            f"from_x {start:g} to x {end:g} goes {way}, and it faces the way it goes. "
            "Fix: leave faces out"
        )
    return faces


Start = Annotated[
    Annotated[float, Field(ge=-1, le=2)] | None, AfterValidator(_only_when_moving)
]


def shown_uses(uses: Sequence[Use], found: Presets) -> list[Use]:
    return [use for use in uses if not left_out(use, found)]


def left_out(use: Use, found: Presets) -> bool:
    return use.effect == NAME and not found.magpie.hidden_in_videos


def build_warnings(uses: Sequence[Use], found: Presets) -> list[str]:
    count = sum(use.effect == NAME for use in uses)
    warnings = []
    if count and not found.magpie.hidden_in_videos:
        warnings.append(
            "The magpie won't show, because the hidden magpie is off. "
            "Fix: pmag magpie --hide"
        )
    if count > 1:
        warnings.append(f"The cut has {count} magpies: one is enough.")
    return warnings


def _action(
    on: Canvas,
    does: Does,
    end: Point,
    start: tuple[float | None, float | None],
    height: float,
    faces: Faces | None,
    last_frame_at: float,
) -> tuple[Action, bool]:
    x, y = end[0] * on.width, end[1] * on.height
    way = -1 if faces == "left" else 1
    behind, below = STANDING_HEIGHTS_BEHIND_AND_BELOW.get(does, (0, 0))
    from_x, from_y = start
    start_x = x - way * behind * height if from_x is None else from_x * on.width
    start_y = y + below * height if from_y is None else from_y * on.height
    faces_left = start_x > x if start_x != x else way < 0
    action = Action(
        does,
        (start_x, start_y),
        (x, y),
        height / drawing.standing_height_units(),
        last_frame_at,
    )
    return action, faces_left


def _scene(
    on: Canvas, follow: Follow, end: Point, height: float
) -> list[drawing.Affine]:
    covered = covered_frames(on)
    if follow == "none" or on.scenery is None:
        return [drawing.STILL] * len(covered)
    patch = None
    if follow == "here":
        half = max(HERE_STANDING_HEIGHTS * height, HERE_LEAST_OF_HEIGHT * on.height)
        x, y = end[0] * on.width, end[1] * on.height
        patch = (x - half, y - half, x + half, y + half)
    moved = on.scenery(patch)
    found = []
    for frame in covered:
        a, b, c, d, e, f = (float(n) for n in np.round(moved(frame)[:2], 5).ravel())
        found.append((a, b, c, d, e, f))
    return found


@effect(
    draws=True,
    examples=[
        {"x": 0.5, "y": 0.8, "size": 0.5},
        {"does": "peck", "x": 0.4, "y": 0.9, "size": 0.4, "faces": "left"},
        {"does": "hop", "x": 0.6, "y": 0.8, "from_x": 0.2, "size": 0.4},
        {"does": "land", "x": 0.5, "y": 0.8, "size": 0.3, "follow": "here"},
        {"does": "fly", "x": 0.9, "y": 0.4, "from_x": 0.1, "colour": "white"},
    ],
)
def magpie(
    on: Canvas,
    does: Annotated[
        Does,
        Field(
            description="sit: still, with one slow tilt down and back up. hop: three "
            "small hops with pauses, from from_x to x, then still. peck: tilts down "
            "once, holds and comes back. land: glides in with few wing beats, leans "
            "back and settles. fly: crosses with calm wing beats and glides, and ends "
            "at x and y."
        ),
    ] = "sit",
    x: Annotated[
        float,
        Field(
            ge=-0.5,
            le=1.5,
            description="Where it is once it has arrived, from the left edge, part of "
            "the width, on the picture at the effect's start.",
        ),
    ] = 0.5,
    y: Annotated[
        float,
        Field(
            ge=-0.5,
            le=1.5,
            description="Where the bottom of its belly line rests once it has "
            "arrived, from the top edge, part of the height. Put it on the ledge or "
            "ground it sits on; its tail hangs below.",
        ),
    ] = 0.8,
    from_x: Annotated[
        Start,
        Field(
            description="Where hop, land and fly start, part of the width. Unset: a "
            "few of its own heights behind x."
        ),
    ] = None,
    from_y: Annotated[
        Start,
        Field(
            description="Where hop, land and fly start, part of the height. Unset: "
            "level for hop, above for land, a little below for fly."
        ),
    ] = None,
    size: Annotated[
        float,
        Field(
            ge=0.01,
            le=0.5,
            description="Height of the sitting bird, from the tip of its tail to the "
            "top of its head, part of the height.",
        ),
    ] = 0.03,
    faces: Annotated[
        Faces | None,
        AfterValidator(_the_way_it_goes),
        Field(
            description="right (the default) or left. hop, land and fly face the way "
            "they go from from_x to x, so leave it out when from_x is given; without "
            "from_x it sets the side they come from."
        ),
    ] = None,
    follow: Annotated[
        Follow,
        Field(
            description="scene: it moves with the whole picture, so it stays on its "
            "perch as the camera moves. here: with what is around it, for "
            "something that moves by itself, such as a boat or a cabin. none: it stays "
            "on the screen. With scene or here the effect stays inside one shot."
        ),
    ] = "scene",
    colour: Annotated[
        Colour,
        Field(
            description="The one colour of the silhouette: the darkest tone of the "
            "shot, or a light colour on a dark shot."
        ),
    ] = "#1b1d22",
    opacity: Annotated[
        float, Field(ge=0, le=1, description="0 is clear, 1 is solid.")
    ] = 1,
    soft: Annotated[
        float,
        Field(ge=0, le=0.01, description="Blur to match the shot, part of the height."),
    ] = 0.0004,
    shadow: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="The faint flat shadow under it while it is on the ground; "
            "0 is none.",
        ),
    ] = 0.35,
    motion_fps: MotionFps = 0,
) -> str:
    """A small magpie hidden in a shot, as an abstract one-colour silhouette of the logo, which sits, hops, pecks, lands or flies across, and stays on its perch as the camera moves. It shows only while `pmag magpie --hide` is on."""
    if not shown_frames(on):
        return "null"
    covered = covered_frames(on)
    height = size * on.height
    last_frame_at = max(len(covered) - 1, 1) / on.fps
    action, faces_left = _action(
        on, does, (x, y), (from_x, from_y), height, faces, last_frame_at
    )
    shutter = SHUTTER_OF_A_FRAME / on.fps
    frames = [
        drawing.Frame(
            tuple(
                bird_at(
                    action, (held - covered.start) / on.fps + n * shutter / SUBFRAMES
                )
                for n in range(SUBFRAMES)
            ),
            action.pixels_per_unit,
            faces_left,
            scene,
        )
        for held, scene in zip(
            held_frames(on, motion_fps),
            _scene(on, follow, (x, y), height),
            strict=True,
        )
    ]
    look = drawing.Look(soft * on.height, opacity, shadow)
    size_of_frame = (on.width, on.height)
    drawn = []
    if shadow and any(frame.birds[0].on_the_ground for frame in frames):
        under = drawing.shadow_layer(look, frames, size_of_frame, on.fps, on.cache)
        dark = coloured_on_reel(SHADOW_COLOUR, on.fps)
        drawn.append((under, f"{NAME}_shadow", dark))
    made = drawing.layer(look, frames, size_of_frame, on.fps, on.cache)
    drawn.append((made, NAME, coloured_on_reel(colour, on.fps)))
    return layers_over_shot(on, drawn)
