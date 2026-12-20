from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import Eased
from pocketmagpie.transitions.base import Window, share, transition


@transition(examples=[{}, {"ease": "cubic-in-out"}])
def mix(
    on: Window,
    ease: Annotated[
        Eased,
        Field(
            description="How the blend moves over its length: linear, cubic-in, "
            "cubic-out, cubic-in-out or a curve [x1, y1, x2, y2], as on keys."
        ),
    ] = "linear",
) -> str:
    """Blends one shot into the next, over spare footage of both. Place it with align."""
    # blend truncates to 8 bits, so +0.5 rounds instead.
    # blend counts its frames from 1, so the time is used.
    progress = share(ease, f"T*{on.fps:.6f}/{on.frames - 1}")
    return f"[a][b]blend=all_expr='A*(1-{progress})+B*{progress}+0.5':shortest=1"
