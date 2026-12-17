import math
import random
from typing import Annotated

from pydantic import Field

from pocketmagpie import keys
from pocketmagpie.keys import Key, Keyed
from pocketmagpie.moves.base import Canvas, Pose, View, frame_time, move

AMOUNT = Keyed(0, 0.2)
WAVES_PER_AXIS = 3
SPEED_SPREAD = (0.5, 1.5)
AXES = ("x", "y", "angle")


class Wave:
    def __init__(self, speed: float, rng: random.Random) -> None:
        self.parts = [
            (speed * rng.uniform(*SPEED_SPREAD), rng.uniform(0, 1))
            for _ in range(WAVES_PER_AXIS)
        ]

    def at(self, seconds: float) -> float:
        return (
            sum(math.sin(math.tau * (f * seconds + p)) for f, p in self.parts)
            / WAVES_PER_AXIS
        )

    def expression(self, time: str) -> str:
        terms = (f"sin(2*PI*({f:.6f}*{time}+{p:.6f}))" for f, p in self.parts)
        return f"(({'+'.join(terms)})/{WAVES_PER_AXIS})"


@move(
    examples=[
        {},
        {"amount": 0.02, "speed": 8, "turn": 2, "seed": 3},
        {"amount": [{"at": 0, "value": 0}, {"at": 0.5, "value": 0.05}], "seed": 1},
    ]
)
def shake(
    on: Canvas,
    amount: Annotated[
        float | list[Key],
        AMOUNT,
        Field(
            description="The largest move of the view, as a part of the frame's height."
        ),
    ] = 0,
    speed: Annotated[
        float,
        Field(ge=0.1, le=30, description="How many times a second the view moves."),
    ] = 6,
    turn: Annotated[
        float,
        Field(ge=0, le=10, description="The largest turn of the view, in degrees."),
    ] = 0,
    seed: Annotated[int, Field(description="The same seed gives the same shake.")] = 0,
) -> View:
    """Moves the view along a smooth random path: a hand-held look, a hit, a rumble."""
    rng = random.Random(seed)
    waves = {axis: Wave(speed, rng) for axis in AXES}
    across = on.height / on.width
    time = frame_time(on)
    size = keys.expression(amount, on.fps, AMOUNT, time)
    at = keys.on_frames(amount, on.fps, AMOUNT)

    def pose(number: int) -> Pose:
        seconds = (number + on.first_frame) / on.fps
        size_now = at(number)
        return Pose(
            1,
            0.5 + size_now * across * waves["x"].at(seconds),
            0.5 + size_now * waves["y"].at(seconds),
            turn * waves["angle"].at(seconds),
        )

    return View(
        zoom="1",
        x=f"(0.5+{size}*{across:.6f}*{waves['x'].expression(time)})",
        y=f"(0.5+{size}*{waves['y'].expression(time)})",
        angle=f"({turn:.6f}*{waves['angle'].expression(time)})",
        largest_zoom=1,
        pose_on_frame=pose,
    )
