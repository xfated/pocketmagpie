from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Colour
from pocketmagpie.transitions.base import Window, cut_frame, transition
from pocketmagpie.transitions.cut import first_then_next


def _fade(way: str, frames: int, colour: str) -> str:
    if frames < 1:
        return ""
    return f",fade=t={way}:s=0:n={frames}:color={colour.replace('#', '0x')}"


@transition(examples=[{}, {"colour": "white"}], needs_overlap=False)
def dip(
    on: Window,
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "black",
) -> str:
    """The shot before fades out to a colour and the next fades in from it, with no overlap, so it has no align."""
    here = cut_frame(on.frames)
    out = _fade("out", here - 1, colour)
    into = _fade("in", on.frames - here - 1, colour)
    return first_then_next(on, out, into)
