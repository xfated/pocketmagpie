from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.layers.radial import subpixel_zoom
from pocketmagpie.transitions.base import (
    Window,
    cut_frame,
    in_whole_frames,
    smoothstep,
    transition,
)
from pocketmagpie.transitions.cut import first_then_next
from pocketmagpie.transitions.dip import hold_frames

SPEED_UP_EXPONENT = 1.5


@transition(
    examples=[{}, {"way": "down", "height": 0.6, "hang": 0.3}, {"hang": 0}],
    needs_overlap=False,
    length=0.6,
)
def over(
    on: Window,
    height: Annotated[
        float,
        Field(
            ge=0.05,
            le=1,
            description="How far the view climbs, as added zoom: 1 doubles the "
            "picture at the cut.",
        ),
    ] = 0.6,
    hang: Annotated[
        float,
        Field(
            ge=0, le=0.6, description="The part of the length it hangs round the cut."
        ),
    ] = 0.15,
    way: Annotated[
        Literal["up", "down"],
        Field(description="up climbs over the top, down ducks under the bottom."),
    ] = "up",
) -> str:
    """Over the top: the view climbs, hangs for a moment, cuts, and drops into the next shot, fastest late, with a soft landing."""
    here, last = cut_frame(on.frames), on.frames - 1
    hung = hang * on.frames / on.fps
    before, after = hold_frames(hung, on.fps, here, on.frames - here)
    top_from, top_until = here - 1 - before, here + after
    edge = 0 if way == "up" else 1

    def zoomed(moved: str, first_frame: int) -> str:
        zoom = f"(1+{height:.6f}*{moved})"
        return "," + subpixel_zoom(zoom, 0.5, edge, first_frame)

    climbed = smoothstep(
        f"1-pow(1-min(1,ld(4)/{max(1, top_from)}),{SPEED_UP_EXPONENT})"
    )
    left = f"max(0,min(1,({last}-ld(4))/{max(1, last - top_until)}))"
    dropping = smoothstep(f"pow(1-{left},{SPEED_UP_EXPONENT})")
    joined = first_then_next(on, zoomed(climbed, 0), zoomed(f"(1-{dropping})", here))
    return f"{joined},{in_whole_frames(on.fps)}"
