from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import UNIT, Ease, Key, expression
from pocketmagpie.transitions.base import Window, transition


@transition(examples=[{}, {"ease": "cubic-in-out"}])
def mix(
    on: Window,
    ease: Annotated[
        Ease,
        Field(
            description="How the blend moves over its length: linear, cubic-in, "
            "cubic-out, cubic-in-out or a curve [x1, y1, x2, y2], as on keys."
        ),
    ] = "linear",
) -> str:
    """Blends one shot into the next, over spare footage of both. Place it with align."""
    if ease != "linear":
        return f"{_weights(on, ease)}[m];[a][b][m]maskedmerge"
    # blend truncates to 8 bits, so +0.5 rounds instead.
    # blend counts its frames from 1, so the time is used.
    progress = f"T*{on.fps:.6f}/{on.frames - 1}"
    return f"[a][b]blend=all_expr='A*(1-{progress})+B*{progress}+0.5':shortest=1"


def _weights(on: Window, ease: Ease) -> str:
    one_pixel = f"color=c=black:s=1x1:r={on.fps:.6f},format=gray"
    keys = [
        Key(at=0, value=0),
        Key(at=on.frames - 1, value=1, ease=ease),
    ]
    weight = expression(keys, on.fps, UNIT, variable="N", exact=True)
    return (
        f"{one_pixel},trim=end_frame={on.frames},geq=lum='255*{weight}+0.5',"
        f"scale={on.width}:{on.height}:flags=neighbor,format=gbrp"
    )
