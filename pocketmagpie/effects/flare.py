from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    Moving,
    channels_on_frames,
    covered_frames,
    effect,
    screened_layer,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Keyed, on_frames
from pocketmagpie.layers import flare as drawing
from pocketmagpie.layers.light import working_plane

POINT = Keyed(-0.5, 1.5)
SIZE = Keyed(0.05, 1)
MOST_GHOSTS = 8
ROWS = 270


@effect(
    examples=[
        {"x": 0.25, "y": 0.3, "strength": 0.9, "size": 0.4},
        {
            "x": [{"at": 0.34, "value": -0.2}, {"at": 0.6, "value": 1.2}],
            "y": 0.35,
            "colour": "#9fc8ff",
            "streak": 0.9,
            "ghosts": 6,
            "seed": 4,
        },
    ],
    draws=True,
)
def flare(
    on: Canvas,
    x: Annotated[
        Moving,
        POINT,
        Field(description="The light, from the left edge, part of the width."),
    ] = 0.25,
    y: Annotated[
        Moving,
        POINT,
        Field(description="The light, from the top edge, part of the height."),
    ] = 0.25,
    strength: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is full.")
    ] = 0.8,
    size: Annotated[
        Moving,
        SIZE,
        Field(description="Reach of the light, as a part of the frame's height."),
    ] = 0.3,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "#ffd9a0",
    ghosts: Annotated[
        int,
        Field(
            ge=0,
            le=MOST_GHOSTS,
            description="Soft discs and rings on the line from the light through "
            "the frame's centre.",
        ),
    ] = 4,
    streak: Annotated[
        KeyedFraction, Field(description="A level line of light through the light.")
    ] = 0.4,
    ring: Annotated[
        KeyedFraction, Field(description="A ring of light round the light.")
    ] = 0.3,
    seed: Annotated[
        int, Field(ge=0, description="The same seed, the same ghosts.")
    ] = 0,
) -> str:
    """A lens flare: a light with a line through it, a ring and ghosts, screened over the video."""
    if not shown_frames(on) or strength == 0:
        return "null"
    x_on, y_on = (on_frames(at, on.fps, POINT) for at in (x, y))
    size_on = on_frames(size, on.fps, SIZE)
    strength_on, streak_on, ring_on = (
        on_frames(share, on.fps, UNIT) for share in (strength, streak, ring)
    )
    covered = covered_frames(on)
    channels = channels_on_frames(colour, on.fps, covered)
    poses = [
        drawing.Pose(
            x=x_on(frame),
            y=y_on(frame),
            size=size_on(frame),
            strength=strength_on(frame),
            streak=streak_on(frame),
            ring=ring_on(frame),
            colour=tuple(channels(frame)),
        )
        for frame in covered
    ]
    made = drawing.layer(
        poses,
        drawing.scattered_ghosts(ghosts, seed),
        working_plane(on, ROWS),
        on.fps,
        on.cache,
    )
    return screened_layer(on, made, "flare")
