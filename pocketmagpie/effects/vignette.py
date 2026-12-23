import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    channel_expressions,
    effect,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression

SOFTNESS = Keyed(0.01, 1)


@effect(
    examples=[
        {"amount": 0.6},
        {"amount": 0.8, "x": 0.3, "y": 0.4},
        {"amount": 1, "size": 0.4, "softness": 0.3, "colour": "white"},
    ]
)
def vignette(
    on: Canvas,
    amount: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is darkest.")
    ] = 0.5,
    x: Annotated[KeyedFraction, Field(description="Centre, from the left edge.")] = 0.5,
    y: Annotated[KeyedFraction, Field(description="Centre, from the top edge.")] = 0.5,
    size: Annotated[
        KeyedFraction,
        Field(
            description="Where the darkening starts, as a part of the way from the centre to the farthest corner."
        ),
    ] = 0,
    softness: Annotated[
        float | list[Key],
        SOFTNESS,
        Field(
            description="How far past the size it takes to reach full darkness, in the same unit."
        ),
    ] = 1,
    colour: Annotated[
        KeyedColour, Field(description=f"What the edges fade to: {KEYED_COLOUR_HELP}")
    ] = "black",
) -> str:
    """Fade the frame towards its edges, to black or to a colour."""
    strength = expression(amount, on.fps, UNIT, variable="T")
    across, down = _centre(x, on.width, on.fps), _centre(y, on.height, on.fps)
    reach = _farthest_corner(x, y, on)
    away = f"hypot(X-{across},Y-{down})/{reach}"
    started = expression(size, on.fps, UNIT, variable="T")
    spread = expression(softness, on.fps, SOFTNESS, variable="T")
    share = f"({strength})*pow(clip((({away})-({started}))/({spread}),0,1),2)"
    red, green, blue = channel_expressions(colour, on.fps)
    drawn = f"geq=r='{red}':g='{green}':b='{blue}':a='255*{share}+0.5'"
    shown = shown_frames(on)
    source = f"color=c=black:s={on.width}x{on.height}:r={on.fps},format=gbrap"
    timed = on_reel_time(on, shown)
    moves = any(
        isinstance(each, list) for each in (amount, x, y, size, softness, colour)
    )
    if moves:
        layer = f"{source},trim=end_frame={len(shown)},{timed},{drawn}"
    else:
        held = f"loop=loop={len(shown) - 1}:size=1"
        layer = f"{source},trim=end_frame=1,{drawn},{held},{timed}"
    return over_the_shot(
        f"{layer},{just_before_each_frame(on)}",
        f"{on.instance}_edges",
        "overlay=format=gbrp:eof_action=pass:repeatlast=0",
    )


def _centre(place: float | list[Key], length: int, fps: float) -> str:
    if not isinstance(place, list):
        return f"{place * length:.6f}"
    return f"({expression(place, fps, UNIT, variable='T')})*{length}"


def _farthest_corner(x: float | list[Key], y: float | list[Key], on: Canvas) -> str:
    if not isinstance(x, list) and not isinstance(y, list):
        return f"{math.hypot(max(x, 1 - x) * on.width, max(y, 1 - y) * on.height):.6f}"
    left = f"({expression(x, on.fps, UNIT, variable='T')})"
    top = f"({expression(y, on.fps, UNIT, variable='T')})"
    return f"hypot(max({left},1-{left})*{on.width},max({top},1-{top})*{on.height})"
