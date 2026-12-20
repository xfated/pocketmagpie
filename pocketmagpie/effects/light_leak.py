from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    ColourKey,
    KeyedColour,
    KeyedFraction,
    channel_expressions,
    colour_channels,
    covered_frames,
    effect,
    enabled_on,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression

SIZE = Keyed(0.05, 3)
PLANE_ROWS = 48
X_VARIABLE, Y_VARIABLE, SIZE_VARIABLE, STRENGTH_VARIABLE, GLOW_VARIABLE = range(4, 9)


def channel_shares(colour: str | list[ColourKey], fps: float) -> list[str]:
    if isinstance(colour, list):
        return [f"({level})/255" for level in channel_expressions(colour, fps)]
    return [f"{level / 255:.6f}" for level in colour_channels(colour)]


def _glow(on: Canvas, plane_width: int, settings: dict[str, float | list[Key]]) -> str:
    keyed = {
        name: expression(value, on.fps, bounds, variable="T")
        for name, (value, bounds) in {
            "x": (settings["x"], UNIT),
            "y": (settings["y"], UNIT),
            "size": (settings["size"], SIZE),
            "strength": (settings["strength"], UNIT),
        }.items()
    }
    across = f"((X+0.5)/{plane_width}-ld({X_VARIABLE}))*{on.width / on.height:.6f}"
    down = f"((Y+0.5)/{PLANE_ROWS}-ld({Y_VARIABLE}))"
    reach = f"hypot({across},{down})/ld({SIZE_VARIABLE})"
    return (
        f"st({X_VARIABLE},{keyed['x']});st({Y_VARIABLE},{keyed['y']})"
        f";st({SIZE_VARIABLE},{keyed['size']});st({STRENGTH_VARIABLE},{keyed['strength']})"
        f";st({GLOW_VARIABLE},ld({STRENGTH_VARIABLE})*pow(max(0,1-{reach}),2)*255)"
    )


@effect(
    examples=[
        {},
        {"colour": "#ff3000", "x": 0.1, "y": 0.2, "size": 0.8, "strength": 0.6},
    ]
)
def light_leak(
    on: Canvas,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "#ff9040",
    strength: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is full.")
    ] = 0.8,
    x: Annotated[KeyedFraction, Field(description="Centre, from the left edge.")] = 0.5,
    y: Annotated[KeyedFraction, Field(description="Centre, from the top edge.")] = 0.5,
    size: Annotated[
        float | list[Key],
        SIZE,
        Field(description="Reach of the glow, as a part of the frame's height."),
    ] = 0.5,
) -> str:
    """Add a soft glow of colour over the frame."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    plane_width = max(1, round(PLANE_ROWS * on.width / on.height))
    glow = _glow(on, plane_width, {"x": x, "y": y, "size": size, "strength": strength})
    light = ":".join(
        f"{plane}='{glow};ld({GLOW_VARIABLE})*{share}'"
        for plane, share in zip("rgb", channel_shares(colour, on.fps), strict=True)
    )
    plane = (
        f"color=c=black:s={plane_width}x{PLANE_ROWS}:r={on.fps},format=gbrp"
        f",{on_reel_time(on, shown)}"
        f",geq={light}"
        f",scale={on.width}:{on.height}:flags=bilinear"
        f",{just_before_each_frame(on)}"
    )
    mix = f"blend=all_mode=screen:shortest=1:eof_action=pass:{enabled_on(covered_frames(on), on.fps)}"
    return over_the_shot(plane, "glow", mix)
