from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import EASES_LISTED, Ease
from pocketmagpie.transitions.base import Window, eased_weights, transition


@transition(examples=[{}, {"ease": "cubic-in-out"}], length=0.5)
def mix(
    on: Window,
    ease: Annotated[
        Ease,
        Field(description=f"How the blend moves over its length: {EASES_LISTED}"),
    ] = "linear",
) -> str:
    """Blends one shot into the next, over spare footage of both. Place it with align."""
    if ease != "linear":
        weights = eased_weights(on, ease, 0, on.frames - 1, on.frames)
        return f"{weights}[m];[a][b][m]maskedmerge"
    # blend truncates to 8 bits, so +0.5 rounds instead.
    # blend counts its frames from 1, so the time is used.
    progress = f"T*{on.fps:.6f}/{on.frames - 1}"
    return f"[a][b]blend=all_expr='A*(1-{progress})+B*{progress}+0.5':shortest=1"
