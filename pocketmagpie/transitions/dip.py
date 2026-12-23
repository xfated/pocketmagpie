from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction, flat_colour
from pocketmagpie.keys import EASES_THAT_STAY_LISTED, Ease, EaseThatStays
from pocketmagpie.state import Seconds
from pocketmagpie.transitions.base import (
    Window,
    cut_frame,
    eased_weights,
    transition,
)
from pocketmagpie.transitions.cut import first_then_next


def held(wanted: int, frames: int) -> int:
    return max(0, min(wanted, frames - 3))


def hold_frames(hold: Seconds, fps: float, *rooms: int) -> tuple[int, ...]:
    wanted = round(hold * fps)
    shares = [wanted] if len(rooms) == 1 else [wanted // 2, wanted - wanted // 2]
    return tuple(held(share, room) for share, room in zip(shares, rooms, strict=True))


def _fade(way: str, start: int, frames: int, colour: str) -> str:
    if frames < 1:
        return ""
    return f",fade=t={way}:s={start}:n={frames}:color={colour.replace('#', '0x')}"


def fade_out_frames(longest: int, fade_out: float, held: int) -> tuple[int, int]:
    frames = round(longest * fade_out)
    if not frames and held:
        return longest, 1
    return longest - frames, frames


def _faded(
    on: Window,
    way: str,
    start: int,
    frames: int,
    colour: str,
    ease: Ease,
    count: int,
) -> str:
    if frames < 1 or ease == "linear":
        return _fade(way, start, frames, colour)
    shot, flat = f"[{way}_shot]", f"[{way}_colour]"
    under, over = (shot, flat) if way == "out" else (flat, shot)
    weights = eased_weights(on, ease, start, start + frames, count)
    return (
        f",split=2{shot}[{way}_paint];[{way}_paint]{flat_colour(colour)}{flat};"
        f"{weights}[{way}_weight];{under}{over}[{way}_weight]maskedmerge"
    )


@transition(
    examples=[
        {},
        {"colour": "white"},
        {"colour": "white", "hold": 0.1},
        {"colour": "white", "fade_out": 0, "ease": "cubic-out"},
    ],
    needs_overlap=False,
    length=0.4,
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
            "and the fade in, as part of the length; one too long is cut short.",
        ),
    ] = 0,
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How each fade moves: {EASES_THAT_STAY_LISTED}",
            exclude_if=lambda ease: ease == "linear",
        ),
    ] = "linear",
    fade_out: Annotated[
        Fraction,
        Field(
            description="The part of the time before the cut that the fade out takes. "
            "0 leaves the shot before untouched, and the colour jumps in at the cut, "
            "or where the hold starts.",
            exclude_if=lambda part: part == 1,
        ),
    ] = 1,
) -> str:
    """The shot before fades out to a colour and the next fades in from it, with no overlap, so it has no align."""
    here = cut_frame(on.frames)
    before, after = hold_frames(hold, on.fps, here, on.frames - here)
    start, frames = fade_out_frames(here - 1 - before, fade_out, before)
    out = _faded(on, "out", start, frames, colour, ease, here)
    rising = on.frames - here - 1 - after
    into = _faded(on, "in", after, rising, colour, ease, on.frames - here)
    joined = first_then_next(on, out, into)
    # After a maskedmerge or a fade of 2 or 3 frames, concat starts the next shot a frame early.
    return f"{joined},setpts=N/({on.fps}*TB)"
