from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import Key, Keyed, sendcmd_script

AMOUNT = Keyed(0, 0.1)


def _sigma(amount: float | list[Key], height: int) -> float | list[Key]:
    if isinstance(amount, list):
        return [key.model_copy(update={"value": key.value * height}) for key in amount]
    return amount * height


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
    sigma = _sigma(amount, on.height)
    name = f"gblur@{on.instance}"
    first = sigma[0].value if isinstance(sigma, list) else sigma
    blurred = f"{name}=sigma={first:.6f}:sigmaV={first:.6f}:{enabled_on(shown, on.fps)}"
    if not isinstance(sigma, list):
        return blurred
    bounds = Keyed(AMOUNT.low * on.height, AMOUNT.high * on.height)
    sent = sendcmd_script(
        sigma, on.fps, shown, name, ["sigma", "sigmaV"], bounds=bounds
    )
    return f"sendcmd=c='{sent}',{blurred}"
