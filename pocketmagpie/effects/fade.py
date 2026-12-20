from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    Fraction,
    covered_frames,
    effect,
    enabled_on,
    find,
)
from pocketmagpie.keys import Eased, Key


@effect(
    examples=[
        {"way": "in"},
        {"way": "out", "colour": "white"},
        {"way": "out", "ease": "cubic-in", "amount": 0.5},
    ]
)
def fade(
    on: Canvas,
    way: Annotated[Literal["in", "out"], Field(description="In or out.")],
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "black",
    ease: Annotated[
        Eased,
        Field(
            description="How the fade moves over its time: linear, cubic-in, "
            "cubic-out, cubic-in-out or a curve [x1, y1, x2, y2], as on keys."
        ),
    ] = "linear",
    amount: Annotated[
        Fraction,
        Field(description="How far it fades: 1 reaches the colour, 0.5 dims to half."),
    ] = 1,
) -> str:
    """Fade in from a colour, or out to it."""
    frame = 1 / on.fps
    colour_only_on_last_frame = frame if way == "out" else 0
    length = max(on.end - on.start - colour_only_on_last_frame, frame)
    if ease == "linear" and amount == 1:
        return (
            f"fade=t={way}:st={on.start:.6f}:d={length:.6f}"
            f":color={colour.replace('#', '0x')}"
            f":{enabled_on(covered_frames(on), on.fps)}"
        )
    covering = (0, amount) if way == "out" else (amount, 0)
    keys = [
        Key(at=on.start, value=covering[0]),
        Key(at=on.start + length, value=covering[1], ease=ease),
    ]
    return str(find("flat").make(on, colour=colour, opacity=keys))
