from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.keys import EASES_THAT_STAY_LISTED
from pocketmagpie.layers.radial import Aim, aim_at, radial_zoom
from pocketmagpie.transitions.base import CutEase, Window, transition, travelled
from pocketmagpie.transitions.cut import first_then_next


@transition(
    examples=[
        {},
        {"x": 0.3, "y": 0.6, "depth": 6, "blur": 1},
        {"way": "out", "depth": 2.5, "ease": [0.3, 0, 0.2, 1], "fill": "white"},
    ],
    length=0.4,
    version=2,
)
def zoom(
    on: Window,
    x: Annotated[
        Fraction,
        Field(description="The point zoomed into or away from, from the left edge."),
    ] = 0.5,
    y: Annotated[
        Fraction,
        Field(description="The point zoomed into or away from, from the top edge."),
    ] = 0.5,
    depth: Annotated[
        float,
        Field(
            ge=1.1,
            le=8,
            description="How many times larger the shots get at the cut, or smaller "
            "with way out.",
        ),
    ] = 3,
    blur: Annotated[
        Fraction, Field(description="How much the zoom smears outwards. 0 is sharp.")
    ] = 0.6,
    way: Annotated[
        Literal["in", "out"],
        Field(
            description="in zooms into the point and the next shot comes out of it. "
            "out pulls back from it, and the next shot grows from small to fill the "
            "frame."
        ),
    ] = "in",
    ease: Annotated[
        CutEase,
        Field(
            description="How the zoom runs over the whole length, into the cut and "
            f"out of it as one move: {EASES_THAT_STAY_LISTED} linear keeps one speed through "
            "the cut. Left out, it speeds up into the cut and slows down after it."
        ),
    ] = None,
    fill: Annotated[
        Colour,
        Field(
            description="What shows around a shot smaller than the frame, with way out."
        ),
    ] = "black",
) -> str:
    """Zooms into a point with radial blur, and the next shot comes out of the same point, or out of it with way out. Place it with align."""

    def drawn(label: str, arriving: bool) -> str:
        def aimed(seconds: str) -> Aim:
            # scale's n does not start at 0 in ffmpeg 8, so the frame is counted from the time.
            moved = travelled(ease, f"({seconds}*{on.fps:.6f})", on, arriving=arriving)
            zoom = f"(1+({depth - 1:.6f})*{moved})"
            return aim_at(seconds, zoom, x, y, blur, on.fps)

        return radial_zoom(
            label=label,
            motion=aimed,
            width=on.width,
            height=on.height,
            fps=on.fps,
            blur=blur,
            largest_zoom=depth,
            way=way,
            fill=fill,
        )

    return first_then_next(on, drawn("a", False), drawn("b", True))
