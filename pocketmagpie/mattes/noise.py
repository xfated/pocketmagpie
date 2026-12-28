from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import Fraction, looped_still
from pocketmagpie.layers.noise import OutFrom, Ramp, Toward, noise_table
from pocketmagpie.layers.threshold import opened_through
from pocketmagpie.mattes.base import matte, progress
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import Window


def _one_direction(settings: dict[str, Any]) -> None:
    if settings["stretch"] > 1 and settings["angle"] is None:
        raise ValueError(
            "stretch draws streaks along the angle, and there is none. "
            "Fix: give an angle, or leave out stretch"
        )
    point = settings["x"], settings["y"]
    if point.count(None) == 1:
        raise ValueError(
            "a point needs both x and y. Fix: give the other one, or leave both out"
        )
    if settings["angle"] is not None and None not in point:
        raise ValueError(
            "angle and x, y are two ways to open. Fix: leave out angle, or x and y"
        )


@matte(
    settled=_one_direction,
    examples=[
        {"size": 0.3},
        {"x": 0.3, "y": 0.4, "edge": 0.15},
        {"angle": 0, "spread": 0.1, "detail": 1, "edge": 0},
        {"angle": 0, "spread": 0.45, "edge": 0.35, "stretch": 8},
    ],
)
def noise(
    on: Window,
    size: Annotated[
        float,
        Field(ge=0.01, le=1, description="The largest blobs, of the height."),
    ] = 0.2,
    detail: Annotated[
        Fraction,
        Field(description="How much finer structure: 0 is smooth blobs, 1 is ragged."),
    ] = 0.5,
    edge: Annotated[
        float,
        Field(
            ge=0,
            le=0.5,
            description="How soft the boundary is, as a part of the opening. 0 is sharp.",
        ),
    ] = 0.05,
    angle: Annotated[
        float | None,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the way the opening also travels: 0 "
            "is to the right, 90 is down. Left out: no direction.",
        ),
    ] = None,
    spread: Annotated[
        Fraction,
        Field(
            description="With angle or x and y: how ragged the front is. 0 is a "
            "straight wipe or a clean circle, 1 has no direction at all."
        ),
    ] = 0.3,
    x: Annotated[
        Fraction | None,
        Field(description="With y: it opens outwards from here, from the left edge."),
    ] = None,
    y: Annotated[
        Fraction | None,
        Field(description="With x: it opens outwards from here, from the top edge."),
    ] = None,
    seed: Seed = 0,
    stretch: Annotated[
        float,
        Field(
            ge=1,
            le=20,
            description="How many times longer than wide the blobs are, along angle: "
            "above 1 they are streaks. Needs angle.",
        ),
    ] = 1,
) -> str:
    """Opens through an organic pattern: ink, burn holes, a rough brush, a torn edge, or streaks along one direction."""
    ramp: Ramp | None = None
    if angle is not None:
        ramp = Toward(angle)
    elif x is not None and y is not None:
        ramp = OutFrom(x, y)
    table = noise_table(
        on.cache,
        on.width,
        on.height,
        size=size,
        detail=detail,
        seed=seed,
        ramp=ramp,
        spread=spread,
        stretch=stretch,
        along=angle or 0,
    )
    plane = (
        f"{colour.movie_filter(table)},format=gray16le,"
        f"scale={on.width}:{on.height}:flags=bicubic"
    )
    return opened_through(
        plane,
        progress(on),
        size=(on.width, on.height),
        fps=on.fps,
        frames=on.frames,
        edge=edge,
        label=on.label,
        hold=f",{looped_still(on.fps)}",
    )
