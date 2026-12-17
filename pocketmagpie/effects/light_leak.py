from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    KeyedFraction,
    covered_frames,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression

SIZE = Keyed(0.05, 3)
PLANE_ROWS = 48
FINE_TIME_BASE = "settb=AVTB"
NAMED_COLOURS = {"black": "#000000", "white": "#ffffff"}
X_VARIABLE, Y_VARIABLE, SIZE_VARIABLE, STRENGTH_VARIABLE, GLOW_VARIABLE = range(4, 9)


def _channels(colour: str) -> list[float]:
    hexed = NAMED_COLOURS.get(colour, colour).removeprefix("#")
    return [int(hexed[n : n + 2], 16) / 255 for n in (0, 2, 4)]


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
    colour: Annotated[
        Colour, Field(description="black, white or #rrggbb.")
    ] = "#ff9040",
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
    just_before_each_frame = 0.01 / on.fps
    glow = _glow(on, plane_width, {"x": x, "y": y, "size": size, "strength": strength})
    red, green, blue = _channels(colour)
    light = ":".join(
        f"{plane}='{glow};ld({GLOW_VARIABLE})*{share:.6f}'"
        for plane, share in (("r", red), ("g", green), ("b", blue))
    )
    plane = (
        f"color=c=black:s={plane_width}x{PLANE_ROWS}:r={on.fps},format=gbrp"
        f",{FINE_TIME_BASE},setpts=(N+{shown.start})/{on.fps}/TB"
        f",geq={light}"
        f",scale={on.width}:{on.height}:flags=bilinear"
        f",setpts=PTS-{just_before_each_frame:.9f}/TB[glow]"
    )
    mix = f"blend=all_mode=screen:shortest=1:eof_action=pass:{enabled_on(covered_frames(on), on.fps)}"
    return f"null[shot];{plane};[shot][glow]{mix}"
