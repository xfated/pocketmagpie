from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.keys import EASES_THAT_STAY_LISTED, Ease, EaseThatStays
from pocketmagpie.layers.radial import smeared, straight_move_positions
from pocketmagpie.transitions.base import (
    Window,
    eased_to_the_end,
    frame_by_time,
    off_the_frame,
    padded_by,
    room_to_move,
    transition,
)


@transition(
    examples=[
        {},
        {"angle": 90, "way": "out", "blur": 0.6, "ease": "cubic-in-out"},
        {"ease": [0.2, 0.9, 0.3, 1]},
    ],
    version=2,
    length=0.35,
)
def slide(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the way the moving shot goes: 0 is to the right, 90 is down.",
        ),
    ] = 0,
    way: Annotated[
        Literal["in", "out"],
        Field(
            description="in: the next shot slides in over the shot before, which stays still. out: the shot before slides away and uncovers the next, which stays still."
        ),
    ] = "in",
    blur: Annotated[
        Fraction,
        Field(
            description="How far the motion smears, as a part of the move. 0 is sharp."
        ),
    ] = 0,
    ease: Annotated[
        EaseThatStays,
        Field(
            description=f"How the move speeds up and slows down: {EASES_THAT_STAY_LISTED}"
        ),
    ] = "cubic-out",
) -> str:
    """One shot slides over the other, which stays still. Place it with align."""
    still, moving = ("a", "b") if way == "in" else ("b", "a")
    across, down = off_the_frame(angle)
    reach = on.width * across, on.height * down
    paths = [
        [f"{length:.6f}*{_travelled(on, ease, shift, way)}" for length in reach]
        for shift in _shifts(blur)
    ]
    if blur:
        return _smeared_over(on, still, moving, room_to_move(on, reach), paths)
    x, y = paths[0]
    return (
        f"[{still}][{moving}]overlay=x='{x}':y='{y}':eval=frame:format=gbrp:shortest=1"
    )


def _smeared_over(
    on: Window,
    still: str,
    moving: str,
    spare: tuple[int, int],
    paths: list[list[str]],
) -> str:
    crops = [
        f"crop=w={on.width}:h={on.height}"
        f":x='{spare[0]}-trunc({x})':y='{spare[1]}-trunc({y})'"
        for x, y in paths
    ]
    premultiplied = smeared("slide", crops, prefix=f",{padded_by(spare, 'black@0')}")
    # ffmpeg 6.1's overlay=alpha=premultiplied darkens planar RGB by 16 levels, so the
    # still shot is dimmed by the coverage and the smear's light is added on top.
    return (
        f"[{moving}]format=gbrap{premultiplied},split[light][coverage];"
        "[coverage]lutrgb=r=0:g=0:b=0[shadow];"
        f"[{still}][shadow]overlay=alpha=straight:format=gbrp:shortest=1[dimmed];"
        "[light]format=gbrp[lit];[dimmed][lit]blend=all_mode=addition:shortest=1"
    )


def _shifts(blur: float) -> list[float]:
    return [blur * position for position in straight_move_positions(blur)]


def _travelled(on: Window, ease: Ease, shift: float, way: str) -> str:
    steps = max(on.frames - 1, 1)
    frame = frame_by_time(on.fps)
    smear = f"{shift:.6f}*min(1,min({frame},{steps}-{frame}))"
    progress = f"min(1,max(0,{frame}/{steps}+{smear}))"
    shaped = eased_to_the_end(ease, progress)
    return f"({shaped})" if way == "out" else f"(({shaped})-1)"
