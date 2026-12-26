from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationInfo

from pocketmagpie.effects.base import Colour, Fraction
from pocketmagpie.keys import EASES_THAT_STAY_LISTED
from pocketmagpie.layers.radial import Aim, aim_at, radial_zoom
from pocketmagpie.transitions.base import CutEase, Window, transition, travelled
from pocketmagpie.transitions.cut import first_then_next


def _refuse_turn_with_way_out(turn: float, info: ValidationInfo) -> float:
    if turn and info.data.get("way") == "out":
        raise ValueError(
            "turn with way out: a turned shot smaller than the frame is not drawn. "
            "Fix: use way in, or leave turn at 0"
        )
    return turn


@transition(
    examples=[
        {},
        {"x": 0.3, "y": 0.6, "depth": 6, "blur": 1},
        {"way": "out", "depth": 2.5, "ease": [0.3, 0, 0.2, 1], "fill": "white"},
        {"turn": 90},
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
    turn: Annotated[
        float,
        Field(
            ge=-360,
            le=360,
            description="Degrees, clockwise, that the picture has turned at the cut: "
            "the shot before turns from 0 to turn as it zooms in, and the next shot "
            "turns on from -turn to 0. For spinning into something round and out of "
            "the next round thing. Too little depth shows the picture's edge. "
            "On 9:16 and 16:9 with the default blur, x and y 0.5 need 2.8 for 90 degrees, "
            "3.5 for 180 and 4.5 for 360. 0.1 off the middle needs 3.8 for 90 and 5 for "
            "180, and more blur or a point further out needs more. Not with way out.",
        ),
        AfterValidator(_refuse_turn_with_way_out),
    ] = 0,
) -> str:
    """Zooms into a point with radial blur, and the next shot comes out of the same point, or out of it with way out. Place it with align."""

    def drawn(label: str, arriving: bool) -> str:
        def aimed(seconds: str) -> Aim:
            # scale's n does not start at 0 in ffmpeg 8, so the frame is counted from the time.
            moved = travelled(ease, f"({seconds}*{on.fps:.6f})", on, arriving=arriving)
            zoom = f"(1+({depth - 1:.6f})*{moved})"
            aim = aim_at(seconds, zoom, x, y, blur, on.fps)
            if not turn:
                return aim
            at_the_cut = -turn if arriving else turn
            return aim._replace(turn=f"{at_the_cut:.6f}*pow({moved},2)")

        return radial_zoom(
            label=label,
            motion=aimed,
            width=on.width,
            height=on.height,
            fps=on.fps,
            blur=blur,
            way=way,
            fill=fill,
        )

    return first_then_next(on, drawn("a", False), drawn("b", True))
