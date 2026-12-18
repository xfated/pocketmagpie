from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.layers.radial import radial_zoom
from pocketmagpie.transitions.base import Window, cut_frame, transition
from pocketmagpie.transitions.cut import first_then_next


@transition(examples=[{}, {"x": 0.3, "y": 0.6, "depth": 6, "blur": 1}])
def zoom(
    on: Window,
    x: Annotated[
        Fraction, Field(description="The point zoomed into, from the left edge.")
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="The point zoomed into, from the top edge.")
    ] = 0.5,
    depth: Annotated[
        float,
        Field(
            ge=1.1, le=8, description="How many times larger the shots get at the cut."
        ),
    ] = 3,
    blur: Annotated[
        Fraction, Field(description="How much the zoom smears outwards. 0 is sharp.")
    ] = 0.6,
) -> str:
    """Zooms into a point with radial blur, and the next shot comes out of the same point. Place it with align."""
    here = cut_frame(on.frames)
    # scale's n does not start at 0 in ffmpeg 8, so the frame is counted from the time.
    frame = f"(t*{on.fps:.6f})"
    into = _grow(frame, here, depth)
    out = _grow(frame, on.frames - here, depth, shrinking=True)
    return first_then_next(
        on,
        radial_zoom(
            label="a",
            zoom=into,
            width=on.width,
            height=on.height,
            x=x,
            y=y,
            spread=blur,
        ),
        radial_zoom(
            label="b", zoom=out, width=on.width, height=on.height, x=x, y=y, spread=blur
        ),
    )


def _grow(frame: str, frames: int, depth: float, shrinking: bool = False) -> str:
    along = f"min({frame}/{max(frames - 1, 1)},1)"
    eased = f"pow({'(1-' + along + ')' if shrinking else along},2)"
    return f"(1+({depth - 1:.6f})*{eased})"
