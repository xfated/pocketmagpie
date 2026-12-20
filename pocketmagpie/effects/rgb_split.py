import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, enabled_on, shown_frames
from pocketmagpie.keys import TURN, Key, Keyed, on_frames

AMOUNT = Keyed(0, 0.05)
MOVES = {
    "rh": (1, math.cos),
    "rv": (1, math.sin),
    "bh": (-1, math.cos),
    "bv": (-1, math.sin),
}


def _moves(width: int, amount: float, angle: float) -> dict[str, float]:
    turn = math.radians(angle)
    return {
        option: width * amount * sign * direction(turn) / 2
        for option, (sign, direction) in MOVES.items()
    }


def _script(
    name: str,
    on: Canvas,
    shown: range,
    amount: float | list[Key],
    angle: float | list[Key],
) -> str:
    amount_on = on_frames(amount, on.fps, AMOUNT)
    angle_on = on_frames(angle, on.fps, TURN)
    lines: list[str] = []
    sent: dict[str, str] = {}
    for frame in shown:
        moves = _moves(on.width, amount_on(frame), angle_on(frame))
        changed = {
            option: f"{value:.6f}"
            for option, value in moves.items()
            if f"{value:.6f}" != sent.get(option)
        }
        if not changed:
            continue
        sent |= changed
        when = (frame - 0.5) / on.fps
        sends = ", ".join(
            f"{name} {option} {value}" for option, value in changed.items()
        )
        lines.append(f"{when:.6f} {sends}")
    return ";".join(lines)


@effect(
    examples=[
        {"amount": 0.02},
        {"amount": 0.03, "angle": 90},
        {"amount": 0.03, "angle": [{"at": 0, "value": 0}, {"at": 0.5, "value": 90}]},
    ]
)
def rgb_split(
    on: Canvas,
    amount: Annotated[
        float | list[Key],
        AMOUNT,
        Field(description="Distance of red from blue, as a part of the frame's width."),
    ] = 0.01,
    angle: Annotated[
        float | list[Key],
        TURN,
        Field(description="Degrees, clockwise from pointing right; red goes this way."),
    ] = 0,
) -> str:
    """Move the red and the blue apart."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    name = f"rgbashift@{on.instance}"
    first = _moves(
        on.width,
        on_frames(amount, on.fps, AMOUNT)(shown.start),
        on_frames(angle, on.fps, TURN)(shown.start),
    )
    options = ":".join(f"{option}={round(value)}" for option, value in first.items())
    shifted = f"{name}={options}:{enabled_on(shown, on.fps)}"
    if not isinstance(amount, list) and not isinstance(angle, list):
        return shifted
    return f"sendcmd=c='{_script(name, on, shown, amount, angle)}',{shifted}"
