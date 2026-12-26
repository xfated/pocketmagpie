from typing import Annotated

from pydantic import Field

from pocketmagpie import keys
from pocketmagpie.keys import UNIT, Key, Keyed
from pocketmagpie.moves.base import Canvas, Pose, View, frame_time, move
from pocketmagpie.state import frame_at

PULL = Keyed(0, 1, overshoot=(0, 1.2))


@move(
    examples=[
        {},
        {
            "x": 0.3,
            "y": 0.4,
            "zoom": 2,
            "pull": [
                {"at": 0, "value": 0},
                {"at": 0.15, "value": 1, "ease": "cubic-out"},
            ],
        },
        {"x": [{"at": 0, "value": 0.3}, {"at": 1, "value": 0.7}], "zoom": 1.8},
    ]
)
def lean(
    on: Canvas,
    x: Annotated[
        float | list[Key],
        UNIT,
        Field(description="The spot leant towards, from the left edge of the picture."),
    ] = 0.5,
    y: Annotated[
        float | list[Key],
        UNIT,
        Field(description="The spot leant towards, from the top edge of the picture."),
    ] = 0.5,
    zoom: Annotated[
        float, Field(ge=1.001, le=8, description="The magnification at a full lean.")
    ] = 1.3,
    pull: Annotated[
        float | list[Key],
        PULL,
        Field(
            description="How far the view has leaned: 0 is the whole picture, 1 is a "
            "full lean. An ease may carry it past 1."
        ),
    ] = 1,
) -> View:
    """Leans the view towards one spot of the picture and never shows an edge: a snap zoom, a tug, a slow push or following something."""
    time = frame_time(on)
    x_on, y_on = (keys.on_frames(spot, on.fps, UNIT) for spot in (x, y))
    pull_on = keys.on_frames(pull, on.fps, PULL)
    nearest_edge = 0.5 / zoom

    def magnification(pulled: float) -> float:
        return 1 + (zoom - 1) * pulled

    def centre(spot: float, magnified: float) -> float:
        held = min(max(spot, nearest_edge), 1 - nearest_edge)
        return 0.5 + (held - 0.5) * (1 - 1 / magnified) / (1 - 1 / zoom)

    def pose(number: int) -> Pose:
        magnified = magnification(pull_on(number))
        return Pose(
            magnified,
            centre(x_on(number), magnified),
            centre(y_on(number), magnified),
            0,
        )

    magnified_expression = (
        f"(1+{zoom - 1:.6f}*({keys.expression(pull, on.fps, PULL, time)}))"
    )

    def centred(spot: float | list[Key]) -> str:
        said = keys.expression(spot, on.fps, UNIT, time)
        held = f"min(max({said},{nearest_edge:.6f}),{1 - nearest_edge:.6f})"
        return f"(0.5+({held}-0.5)*(1-1/{magnified_expression})/{1 - 1 / zoom:.6f})"

    keyed_frames = (
        range(frame_at(pull[0].at, on.fps), frame_at(pull[-1].at, on.fps) + 1)
        if isinstance(pull, list)
        else range(1)
    )
    return View(
        zoom=magnified_expression,
        x=centred(x),
        y=centred(y),
        angle="0",
        largest_zoom=magnification(max(map(pull_on, keyed_frames))),
        pose_on_frame=pose,
    )
