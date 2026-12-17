import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, enabled_on, shown_frames
from pocketmagpie.keys import Key, Keyed, sendcmd_script

AMOUNT = Keyed(0, 0.05)
MOVES = {
    "rh": (1, math.cos),
    "rv": (1, math.sin),
    "bh": (-1, math.cos),
    "bv": (-1, math.sin),
}


def _pixels(amount: float | list[Key], width: int, factor: float) -> float | list[Key]:
    if isinstance(amount, list):
        return [
            key.model_copy(update={"value": key.value * width * factor})
            for key in amount
        ]
    return amount * width * factor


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
    moves = {
        option: _pixels(amount, on.width, sign * direction(turn) / 2)
        for option, (sign, direction) in MOVES.items()
    }
    start = {
        option: value[0].value if isinstance(value, list) else value
        for option, value in moves.items()
    }
    options = ":".join(f"{option}={round(value)}" for option, value in start.items())
    shifted = f"{name}={options}:{enabled_on(shown, on.fps)}"
    if not isinstance(amount, list):
        return shifted
    bounds = Keyed(-AMOUNT.high * on.width, AMOUNT.high * on.width)
    sent = ";".join(
        sendcmd_script(value, on.fps, shown, name, [option], bounds=bounds)
        for option, value in moves.items()
        if isinstance(value, list)
    )
    return f"sendcmd=c='{sent}',{shifted}"
