import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Fraction
from pocketmagpie.mattes.base import grey_frames, matte, progress
from pocketmagpie.transitions.base import Window


@matte(
    examples=[{}, {"angle": 45}, {"around": [0.5, 0.5]}],
    unsaved={"around": None},
)
def wipe(
    on: Window,
    angle: Annotated[
        float,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the way the edge moves: 0 is to the right, 90 is down. With around, above 180 turns the edge counterclockwise.",
        ),
    ] = 0,
    around: Annotated[
        tuple[Fraction, Fraction] | None,
        Field(
            description="[x, y] as parts of the frame: the edge turns round this point like the hand of a clock, from the top, clockwise."
        ),
    ] = None,
) -> str:
    """A straight edge at any angle, or one that turns round a point."""
    if around:
        return _clock(on, around, counterclockwise=angle > 180)
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    reach = (on.width * abs(across) + on.height * abs(down)) / 2
    along = f"((X+0.5-{on.width / 2})*{across:.9f}+(Y+0.5-{on.height / 2})*{down:.9f})"
    edge = f"(-{reach:.6f}+2*{reach:.6f}*{progress(on)})"
    return grey_frames(on, f"if(lt({along},{edge}),255,0)")


def _clock(on: Window, around: tuple[float, float], counterclockwise: bool) -> str:
    dx = f"(X+0.5-{on.width * around[0]:.6f})"
    dy = f"(Y+0.5-{on.height * around[1]:.6f})"
    sideways = f"-{dx}" if counterclockwise else dx
    from_the_top = f"mod(atan2({sideways},-{dy})+2*PI,2*PI)"
    return grey_frames(on, f"if(lt({from_the_top},2*PI*{progress(on)}),255,0)")
