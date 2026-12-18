import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, enabled_on, shown_frames
from pocketmagpie.keys import Key, Keyed, first_value, scaled, sendcmd_script

AMOUNT = Keyed(0, 0.05)
MOVES = {
    "rh": (1, math.cos),
    "rv": (1, math.sin),
    "bh": (-1, math.cos),
    "bv": (-1, math.sin),
}


def _bounds(on: Canvas, factor: float) -> Keyed:
    far = AMOUNT.high * on.width * factor
    return Keyed(min(0, far), max(0, far))


@effect(examples=[{"amount": 0.02}, {"amount": 0.03, "angle": 90}])
def rgb_split(
    on: Canvas,
    amount: Annotated[
        float | list[Key],
        AMOUNT,
        Field(description="Distance of red from blue, as a part of the frame's width."),
    ] = 0.01,
    angle: Annotated[
        float,
        Field(description="Degrees, clockwise from pointing right; red goes this way."),
    ] = 0,
) -> str:
    """Move the red and the blue apart."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    name = f"rgbashift@{on.instance}"
    turn = math.radians(angle)
    factors = {
        option: sign * direction(turn) / 2
        for option, (sign, direction) in MOVES.items()
    }
    moves = {
        option: scaled(amount, on.width * factor) for option, factor in factors.items()
    }
    options = ":".join(
        f"{option}={round(first_value(value))}" for option, value in moves.items()
    )
    shifted = f"{name}={options}:{enabled_on(shown, on.fps)}"
    if not isinstance(amount, list):
        return shifted
    sent = ";".join(
        sendcmd_script(
            value, on.fps, shown, name, [option], bounds=_bounds(on, factors[option])
        )
        for option, value in moves.items()
        if isinstance(value, list)
    )
    return f"sendcmd=c='{sent}',{shifted}"
