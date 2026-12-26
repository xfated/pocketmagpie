from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    coloured_on_reel,
    covered_frames,
    effect,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, on_frames
from pocketmagpie.layers import rain as drawing


@effect(
    examples=[
        {},
        {
            "density": 0.8,
            "opacity": 0.7,
            "colour": "#a0c0ff",
            "angle": -15,
            "speed": 3,
            "length": 0.08,
            "blur": 0.002,
            "seed": 3,
        },
    ],
    needs_reel_time=True,
)
def rain(
    on: Canvas,
    density: Annotated[
        KeyedFraction,
        Field(description="0 is no rain, 1 is a downpour. More only adds drops."),
    ] = 0.5,
    opacity: Annotated[
        KeyedFraction, Field(description="0 is clear, 1 is solid.")
    ] = 0.6,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "white",
    angle: Annotated[
        float,
        Field(
            ge=-60,
            le=60,
            description="Degrees off vertical: positive leans so that drops fall to the right.",
        ),
    ] = 10,
    speed: Annotated[
        float,
        Field(
            gt=0,
            le=10,
            description="Frame heights a middle drop falls in a second. Near drops are faster.",
        ),
    ] = 2,
    length: Annotated[
        float,
        Field(
            gt=0,
            le=0.5,
            description="Streak length of a middle drop, as a part of the frame's height.",
        ),
    ] = 0.05,
    blur: Annotated[
        float,
        Field(
            ge=0,
            le=0.01,
            description="Softness of the streaks, as a part of the frame's height.",
        ),
    ] = 0.0007,
    seed: Annotated[int, Field(ge=0, description="The same seed, the same rain.")] = 0,
) -> str:
    """Falling rain streaks over the video. Near drops are longer, thicker, faster and brighter; the rain carries on through cuts."""
    if not shown_frames(on):
        return "null"
    density_on = on_frames(density, on.fps, UNIT)
    opacity_on = on_frames(opacity, on.fps, UNIT)
    moments = [
        drawing.Moment(density_on(frame), opacity_on(frame))
        for frame in covered_frames(on)
    ]
    look = drawing.Look(angle, speed, length, blur, seed)
    made = drawing.layer(
        look,
        moments,
        covered_frames(on).start,
        (on.width, on.height),
        on.fps,
        on.cache,
    )
    return layer_over_shot(on, made, "rain", coloured_on_reel(on, "rain", colour))
