import math
from typing import Annotated, Any

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window


def _many_bands_take_no_point(settings: dict[str, Any]) -> None:
    if settings["count"] > 1 and (settings["x"], settings["y"]) != (0.5, 0.5):
        raise ValueError(
            f"count {settings['count']} spreads the bands over the whole frame, so "
            "x and y would change nothing. Fix: leave out x and y, or count"
        )


@matte(
    examples=[
        {},
        {"angle": 0, "x": 0.35},
        {"angle": 45, "x": 0.2, "y": 0.7},
        {"count": 8},
    ],
    unsaved={"count": 1},
    settled=_many_bands_take_no_point,
)
def band(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=180,
            description="Degrees, clockwise, of the way the band's two edges move apart: 0 is left and right, 90 is up and down.",
        ),
    ] = 90,
    x: Annotated[
        Fraction, Field(description="A point on its line, from the left edge.")
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="A point on its line, from the top edge.")
    ] = 0.5,
    count: Annotated[
        int,
        Field(
            ge=1,
            le=20,
            description="This many equal bands across the frame, each opening from its own middle, for blinds. Above 1, x and y are refused.",
        ),
    ] = 1,
) -> str:
    """A band that opens both ways from a line through a point: a bar that grows, a barn door."""
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    if count > 1:
        return _blinds(on, across, down, count)
    left, top = on.width * x, on.height * y
    corners = [(0, 0), (on.width, 0), (0, on.height), (on.width, on.height)]
    reach = max(abs((cx - left) * across + (cy - top) * down) for cx, cy in corners)
    away = f"abs((X+0.5-{left:.6f})*{across:.9f}+(Y+0.5-{top:.6f})*{down:.9f})"
    return grey_frames(on, f"if(lt({away},{reach:.6f}*{progress(on)}),255,0)")


def _blinds(on: Window, across: float, down: float, count: int) -> str:
    extent = on.width * abs(across) + on.height * abs(down)
    each = extent / count
    along = (
        f"((X+0.5-{on.width / 2})*{across:.9f}+(Y+0.5-{on.height / 2})*{down:.9f}"
        f"+{extent / 2:.6f})"
    )
    away = f"abs(mod({along},{each:.9f})-{each / 2:.9f})"
    # A little over half a band, so that no pixel on a boundary stays black.
    reach = f"{each / 2 * (1 + 1e-6):.9f}*{progress(on)}"
    return grey_frames(on, f"if(lt({away},{reach}),255,0)")
