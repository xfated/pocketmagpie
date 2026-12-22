from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.keys import NAMED_EASES
from pocketmagpie.layers.radial import STRAIGHT_MOVE_SAMPLES, smeared
from pocketmagpie.transitions.base import Window, off_the_frame, transition

type NamedEase = Literal["linear", "cubic-in", "cubic-out", "cubic-in-out"]


@transition(
    examples=[
        {},
        {"angle": 90, "way": "out", "blur": 0.6, "ease": "cubic-in-out"},
    ],
    version=2,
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
        NamedEase, Field(description="How the move speeds up and slows down.")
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
        return _smeared_over(on, still, moving, paths)
    x, y = paths[0]
    return (
        f"[{still}][{moving}]overlay=x='{x}':y='{y}':eval=frame:format=gbrp:shortest=1"
    )


def _smeared_over(on: Window, still: str, moving: str, paths: list[list[str]]) -> str:
    clear_around = ",pad=w=3*iw:h=3*ih:x=iw:y=ih:color=black@0"
    crops = [
        f"crop=w={on.width}:h={on.height}"
        f":x='{on.width}-trunc({x})':y='{on.height}-trunc({y})'"
        for x, y in paths
    ]
    premultiplied = smeared("slide", crops, prefix=clear_around)
    # ffmpeg 6.1's overlay=alpha=premultiplied darkens planar RGB by 16 levels, so the
    # still shot is dimmed by the coverage and the smear's light is added on top.
    return (
        f"[{moving}]format=gbrap{premultiplied},split[light][coverage];"
        "[coverage]lutrgb=r=0:g=0:b=0[shadow];"
        f"[{still}][shadow]overlay=alpha=straight:format=gbrp:shortest=1[dimmed];"
        "[light]format=gbrp[lit];[dimmed][lit]blend=all_mode=addition:shortest=1"
    )


def _shifts(blur: float) -> list[float]:
    if not blur:
        return [0]
    return [
        blur * (number / (STRAIGHT_MOVE_SAMPLES - 1) - 0.5)
        for number in range(STRAIGHT_MOVE_SAMPLES)
    ]


def _travelled(on: Window, ease: NamedEase, shift: float, way: str) -> str:
    steps = max(on.frames - 1, 1)
    # overlay counts n from 1 on the window's first frame and crop from 0, so both
    # use the time.
    frame = f"round(t*{on.fps:.6f})"
    smear = f"{shift:.6f}*min(1,min({frame},{steps}-{frame}))"
    progress = f"min(1,max(0,{frame}/{steps}+{smear}))"
    eased = NAMED_EASES[ease][1].format(p=progress)
    return f"({eased})" if way == "out" else f"(({eased})-1)"
