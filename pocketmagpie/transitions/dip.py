from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Colour
from pocketmagpie.state import Seconds
from pocketmagpie.transitions.base import Window, cut_frame, transition
from pocketmagpie.transitions.cut import first_then_next


def held(wanted: int, frames: int) -> int:
    return max(0, min(wanted, frames - 3))


def _fade(way: str, start: int, frames: int, colour: str) -> str:
    if frames < 1:
        return ""
    return f",fade=t={way}:s={start}:n={frames}:color={colour.replace('#', '0x')}"


@transition(
    examples=[{}, {"colour": "white"}, {"colour": "white", "hold": 0.1}],
    needs_overlap=False,
)
def dip(
    on: Window,
    colour: Annotated[Colour, Field(description="black, white or #rrggbb.")] = "black",
    hold: Annotated[
        Seconds,
        Field(
            ge=0,
            le=10,
            description="Seconds the picture stays all colour between the fade out "
            "and the fade in, as part of the length. A hold too long for the length "
            "is cut short to leave a frame of fade on each side. At the end of the "
            "reel the colour holds to the last frame.",
        ),
    ] = 0,
) -> str:
    """The shot before fades out to a colour and the next fades in from it, with no overlap, so it has no align."""
    here = cut_frame(on.frames)
    wanted = round(hold * on.fps)
    before = held(wanted // 2, here)
    after = held(wanted - wanted // 2, on.frames - here)
    out = _fade("out", 0, here - 1 - before, colour)
    into = _fade("in", after, on.frames - here - 1 - after, colour)
    return first_then_next(on, out, into)
