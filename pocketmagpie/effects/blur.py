from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import Key, Keyed, first_value, scaled, sendcmd_script

AMOUNT = Keyed(0, 0.1)


@effect(examples=[{"amount": 0.01}, {"amount": 0.05}])
def blur(
    on: Canvas,
    amount: Annotated[
        float | list[Key],
        AMOUNT,
        Field(description="Softness, as a part of the frame's height."),
    ] = 0.02,
) -> str:
    """Soften the frame."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    sigma = scaled(amount, on.height)
    name = f"gblur@{on.instance}"
    first = first_value(sigma)
    blurred = f"{name}=sigma={first:.6f}:sigmaV={first:.6f}:{enabled_on(shown, on.fps)}"
    if not isinstance(sigma, list):
        return blurred
    bounds = Keyed(AMOUNT.low * on.height, AMOUNT.high * on.height)
    sent = sendcmd_script(
        sigma, on.fps, shown, name, ["sigma", "sigmaV"], bounds=bounds
    )
    return f"sendcmd=c='{sent}',{blurred}"
