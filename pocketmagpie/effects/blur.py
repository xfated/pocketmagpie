import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import Key, Keyed, first_value, scaled, sendcmd_prefix

AMOUNT = Keyed(0, 0.1)
# Measured: dblur spreads a dot with a standard deviation of its radius times the root of 2.
LINE_SPREAD_PER_RADIUS = math.sqrt(2)


@effect(examples=[{"amount": 0.01}, {"amount": 0.05}])
def blur(
    on: Canvas,
    amount: Annotated[
        float | list[Key],
        AMOUNT,
        Field(description="Softness, as a part of the frame's height."),
    ] = 0.02,
    angle: Annotated[
        float | None,
        Field(
            ge=0,
            le=360,
            exclude_if=lambda angle: angle is None,
            description="Blur only along this line, like motion blur: degrees, "
            "clockwise from pointing right. Without it the blur is round.",
        ),
    ] = None,
) -> str:
    """Soften the frame."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    if angle is None:
        name, per_spread, options = "gblur", 1.0, ["sigma", "sigmaV"]
        fixed = ""
    else:
        name, per_spread, options = "dblur", 1 / LINE_SPREAD_PER_RADIUS, ["radius"]
        fixed = f"angle={angle:.6f}:"
    name = f"{name}@{on.instance}"
    pixels = on.height * per_spread
    size = scaled(amount, pixels)
    first = ":".join(f"{option}={first_value(size):.6f}" for option in options)
    blurred = f"{name}={fixed}{first}:{enabled_on(shown, on.fps)}"
    bounds = Keyed(AMOUNT.low * pixels, AMOUNT.high * pixels)
    sent = sendcmd_prefix(size, on.fps, shown, name, options, bounds)
    return f"{sent}{blurred}"
