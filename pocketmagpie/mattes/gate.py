from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import Fraction, looped_still
from pocketmagpie.effects.gate import (
    MASK_VERSION,
    PAIR_HELP,
    RATIO,
    RATIO_HELP,
    SCALE,
    SCALE_HELP,
    CentreX,
    CentreY,
    Rounding,
    gate_mask,
    gate_opening,
)
from pocketmagpie.layers import cached_layer
from pocketmagpie.mattes.base import matte, refuse_pacing
from pocketmagpie.transitions.base import Window


def _fixed_shape(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The gate matte is a fixed shape")


@matte(
    settled=_fixed_shape,
    examples=[
        {"ratio": 1.7778, "scale": 0.95, "round": 0.16},
        {"round": 0.2},
    ],
)
def gate(
    on: Window,
    ratio: Annotated[
        float | None,
        Field(
            ge=RATIO.low,
            le=RATIO.high,
            description=f"{RATIO_HELP} null is the shape of the frame, or of the "
            "inset's box.",
        ),
    ] = None,
    scale: Annotated[
        float, Field(ge=SCALE.low, le=SCALE.high, description=SCALE_HELP)
    ] = 1,
    x: CentreX = 0.5,
    y: CentreY = 0.5,
    round: Rounding = 0,
    pair: Annotated[Fraction, Field(description=PAIR_HELP)] = 0,
) -> str:
    """White inside the window that the gate effect leaves open, black outside: a box with round corners that holds still. It is a fixed shape, so the pace settings (ease, way, from, to) change nothing and are refused."""
    size = (on.width, on.height)
    window = gate_opening(
        size, ratio or on.width / on.height, scale, (x, y), round, 0, 1, pair
    )
    made = cached_layer(
        "gate-matte",
        [window, size, on.fps, MASK_VERSION],
        [(255 - gate_mask(window, size)).tobytes()],
        size,
        on.fps,
        on.cache,
    )
    return (
        f"{colour.movie_filter(made)},{looped_still(on.fps)},"
        f"format=gray,trim=end_frame={on.frames}"
    )
