import math
from typing import Annotated, NamedTuple

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    Moving,
    effect,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
    tinted_on_reel,
)
from pocketmagpie.keys import UNIT, Key, Keyed, expression

SOFTNESS = Keyed(0.01, 1)
MOST_SHRUNK = 8
PIXELS_ACROSS_THE_FADE = 4
# Half a fade past each end, so that the enlarged picture bends only where nothing changes.
WAY_KEPT_PAST_THE_FADE = 0.5


class _Edges(NamedTuple):
    x: Moving
    y: Moving
    size: Moving
    softness: Moving

    def moves(self) -> bool:
        return any(isinstance(each, list) for each in self)

    def way_through_the_fade(self, on: Canvas, across: str, down: str) -> str:
        centre_x, centre_y = (
            _centre(self.x, on.width, on.fps),
            _centre(self.y, on.height, on.fps),
        )
        away = f"hypot({across}-{centre_x},{down}-{centre_y})/{_farthest_corner(self.x, self.y, on)}"
        started = expression(self.size, on.fps, UNIT, variable="T")
        spread = expression(self.softness, on.fps, SOFTNESS, variable="T")
        return f"(({away})-({started}))/({spread})"

    def shrunk_by(self, on: Canvas) -> int:
        thinnest = (
            min(key.value for key in self.softness)
            if isinstance(self.softness, list)
            else self.softness
        )
        fade = thinnest * math.hypot(on.width, on.height) / 2
        return max(1, min(MOST_SHRUNK, int(fade / PIXELS_ACROSS_THE_FADE)))


# geq works out its expression for every pixel, so edges that stand still are drawn once.
def _still_edges(on: Canvas, edges: _Edges, frames: int) -> str:
    way = edges.way_through_the_fade(on, "X", "Y")
    return (
        f"color=c=black:s={on.width}x{on.height}:r={on.fps},format=gray,trim=end_frame=1"
        f",geq=lum='255*pow(clip({way},0,1),2)+0.5',loop=loop={frames - 1}:size=1"
    )


# Edges that move are drawn small on every frame. One more pixel on each side keeps the
# enlarged picture true up to its border. Without a format after it, lut takes 8 bits.
def _moving_edges(on: Canvas, edges: _Edges, timed: str) -> str:
    shrunk, past = edges.shrunk_by(on), WAY_KEPT_PAST_THE_FADE
    width, height = (math.ceil(side / shrunk) + 2 for side in (on.width, on.height))
    across, down = (f"(({axis}-0.5)*{shrunk}-0.5)" for axis in "XY")
    way = edges.way_through_the_fade(on, across, down)
    kept = f"(clip({way},{-past},{1 + past})+{past})/{1 + 2 * past}"
    through = f"clip(val/65535*{1 + 2 * past}-{past},0,1)"
    return (
        f"color=c=black:s={width}x{height}:r={on.fps},format=gray16le,{timed}"
        f",geq=lum='65535*{kept}',scale={width * shrunk}:{height * shrunk}:flags=bilinear"
        f",crop={on.width}:{on.height}:{shrunk}:{shrunk}"
        f",lut=c0='65535*pow({through},2)',format=gray16le,format=gray"
    )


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
    shown = shown_frames(on)
    if not shown:
        return "null"
    timed = on_reel_time(on, shown)
    edges = _Edges(x, y, size, softness)
    if edges.moves():
        share = _moving_edges(on, edges, f"trim=end_frame={len(shown)},{timed}")
    else:
        share = f"{_still_edges(on, edges, len(shown))},{timed}"
    return over_the_shot(
        f"{share},mergeplanes=0x00000000:gbrap"
        f",{tinted_on_reel(on, 'edges', colour, amount)}"
        f",{just_before_each_frame(on)}",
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
