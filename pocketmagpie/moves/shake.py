import math
import random
from typing import Annotated

from pydantic import Field

from pocketmagpie import keys
from pocketmagpie.keys import Key, Keyed
from pocketmagpie.moves.base import Canvas, Pose, View, frame_time, move

AMOUNT = Keyed(0, 0.2)
SHAKE_TURN = Keyed(0, 10)
WAVES_PER_AXIS = 3
SPEED_SPREAD = (0.5, 1.5)


Wave = list[tuple[float, float]]


def random_wave(speed: float, rng: random.Random) -> Wave:
    return [
        (speed * rng.uniform(*SPEED_SPREAD), rng.uniform(0, 1))
        for _ in range(WAVES_PER_AXIS)
    ]


def wave_value(wave: Wave, seconds: float) -> float:
    return sum(math.sin(math.tau * (f * seconds + p)) for f, p in wave) / len(wave)


def wave_expression(wave: Wave, time: str) -> str:
    terms = (f"sin(2*PI*({f:.6f}*{time}+{p:.6f}))" for f, p in wave)
    return f"(({'+'.join(terms)})/{len(wave)})"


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
        float | list[Key],
        SHAKE_TURN,
        Field(description="The largest turn of the view, in degrees."),
    ] = 0,
    seed: Annotated[
        int, Field(ge=0, description="The same seed gives the same shake.")
    ] = 0,
) -> View:
    """Moves the view along a smooth random path: a hand-held look, a hit, a rumble."""
    rng = random.Random(seed)
    x, y, angle = (random_wave(speed, rng) for _ in range(3))
    across = on.height / on.width
    time = frame_time(on)
    amount_expression = keys.expression(amount, on.fps, AMOUNT, time)
    amount_on_frame = keys.on_frames(amount, on.fps, AMOUNT)
    turn_expression = keys.expression(turn, on.fps, SHAKE_TURN, time)
    turn_on_frame = keys.on_frames(turn, on.fps, SHAKE_TURN)

    def pose(number: int) -> Pose:
        frame = number + on.first_frame
        seconds = frame / on.fps
        size = amount_on_frame(frame)
        return Pose(
            1,
            0.5 + size * across * wave_value(x, seconds),
            0.5 + size * wave_value(y, seconds),
            turn_on_frame(frame) * wave_value(angle, seconds),
        )

    return View(
        zoom="1",
        x=f"(0.5+{amount_expression}*{across:.6f}*{wave_expression(x, time)})",
        y=f"(0.5+{amount_expression}*{wave_expression(y, time)})",
        angle=f"({turn_expression}*{wave_expression(angle, time)})",
        largest_zoom=1,
        pose_on_frame=pose,
    )
