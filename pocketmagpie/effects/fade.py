from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    Fraction,
    KeyedColour,
    covered_frames,
    effect,
    enabled_on,
    find,
)
from pocketmagpie.keys import EASES_THAT_STAY_LISTED, EaseThatStays, Key


@effect(
    examples=[
        {"way": "in"},
        {"way": "out", "colour": "white"},
        {"way": "out", "ease": "cubic-in", "amount": 0.5},
    ],
    over_its_span=True,
)
def fade(
    on: Canvas,
    way: Annotated[Literal["in", "out"], Field(description="In or out.")],
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "black",
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How the fade moves over its time: {EASES_THAT_STAY_LISTED}"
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
    left_as_it_was = ease == "linear" and amount == 1
    if left_as_it_was and isinstance(colour, str):
        return (
            f"fade=t={way}:st={on.start:.6f}:d={length:.6f}"
            f":color={colour.replace('#', '0x')}"
            f":{enabled_on(covered_frames(on), on.fps)}"
        )
    start, end = (0, amount) if way == "out" else (amount, 0)
    keys = [
        Key(at=on.start, value=start),
        Key(at=on.start + length, value=end, ease=ease),
    ]
    return str(find("flat").make(on, colour=colour, opacity=keys))
