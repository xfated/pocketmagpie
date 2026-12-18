from typing import Annotated

from pydantic import Field

from pocketmagpie import keys
from pocketmagpie.keys import Key, Keyed
from pocketmagpie.moves.base import Canvas, Pose, View, frame_time, move

ZOOM = Keyed(0.25, 8)
CENTRE = Keyed(0, 1)
TURN = Keyed(-360, 360)


@move(
    examples=[
        {},
        {"zoom": [{"at": 0, "value": 1}, {"at": 0.5, "value": 1.3, "ease": "hold"}]},
        {
            "zoom": [{"at": 0, "value": 1}, {"at": 1, "value": 1.2}],
            "x": [{"at": 0, "value": 0.45}, {"at": 1, "value": 0.55}],
            "rotation": 3,
        },
    ]
)
def frame(
    on: Canvas,
    zoom: Annotated[
        float | list[Key],
        ZOOM,
        Field(description="How much the view is magnified. 1 is the framed picture."),
    ] = 1,
    x: Annotated[
        float | list[Key],
        CENTRE,
        Field(description="The centre of the view, from the left edge of the picture."),
    ] = 0.5,
    y: Annotated[
        float | list[Key],
        CENTRE,
        Field(description="The centre of the view, from the top edge of the picture."),
    ] = 0.5,
    rotation: Annotated[
        float | list[Key],
        TURN,
        Field(description="The turn of the picture in degrees, clockwise."),
    ] = 0,
) -> View:
    """Zoom, centre and turn of the view: a punch-in, a slow push, a pan or a turn."""
    time = frame_time(on)
    at = {
        name: keys.on_frames(value, on.fps, bounds)
        for name, value, bounds in [
            ("zoom", zoom, ZOOM),
            ("x", x, CENTRE),
            ("y", y, CENTRE),
            ("angle", rotation, TURN),
        ]
    }
    return View(
        zoom=keys.expression(zoom, on.fps, ZOOM, time),
        x=keys.expression(x, on.fps, CENTRE, time),
        y=keys.expression(y, on.fps, CENTRE, time),
        angle=keys.expression(rotation, on.fps, TURN, time),
        largest_zoom=_largest(zoom),
        pose_on_frame=lambda number: Pose(
            at["zoom"](number), at["x"](number), at["y"](number), at["angle"](number)
        ),
    )


def _largest(zoom: float | list[Key]) -> float:
    return max(key.value for key in zoom) if isinstance(zoom, list) else zoom
