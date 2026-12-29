import math
from functools import partial
from typing import Annotated, Any, Literal

import numpy as np
from pydantic import AfterValidator, Field

from pocketmagpie.effects.base import (
    Canvas,
    Fraction,
    Moving,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import Keyed, on_frames
from pocketmagpie.layers.bent import bent
from pocketmagpie.layers.cells import Grid, Plane
from pocketmagpie.state import UserError

Side = Literal["left", "right", "top", "bottom", "corners"]
Axis = Literal["h", "v"]
TURN = Keyed(-360, 360)


def _closes_round(parts: int | None) -> int | None:
    if parts is not None and parts % 2:
        raise ValueError(
            "an odd number of parts leaves one seam where the picture does not mirror. "
            "Fix: an even number"
        )
    return parts


def _refuse_clashing_settings(settings: dict[str, Any]) -> None:
    given = [name for name in ("side", "line") if settings.get(name) is not None]
    if settings.get("parts") is not None and given:
        raise UserError(
            f"parts cuts the picture into wedges, so it has no {' or '.join(given)}. "
            f"Fix: leave {' and '.join(given)} out, or leave parts out"
        )


def _wedges(
    on: Canvas, parts: int, x: float, y: float, turn: float, grid: Grid
) -> tuple[Plane, Plane]:
    centre_x, centre_y = x * on.width, y * on.height
    across, down = grid.x - centre_x, grid.y - centre_y
    wedge = 2 * math.pi / parts
    from_the_top = np.mod(np.arctan2(across, -down), 2 * wedge)
    folded = wedge - np.abs(from_the_top - wedge)
    at = folded + math.radians(turn)
    out = np.hypot(across, down)
    return centre_x + out * np.sin(at), centre_y - out * np.cos(at)


def _kaleidoscope(on: Canvas, parts: int, turn: Moving, x: float, y: float) -> str:
    turn_on = on_frames(turn, on.fps, TURN)
    moments = [turn_on(frame) for frame in shown_frames(on)]
    sources = partial(_wedges, on, parts, x, y)
    return bent(on, moments, sources, ["mirror", parts, x, y])


def _length(on: Canvas, axis: Axis) -> int:
    return on.width if axis == "h" else on.height


def _folded(label: str, axis: Axis, length: int, kept: int) -> str:
    copies = -(-length // kept)
    names = [f"{label}_{number}" for number in range(copies)]
    flipped = ";".join(f"[{name}]{axis}flip[{name}f]" for name in names[1::2])
    joined = "".join(
        f"[{name}f]" if number % 2 else f"[{name}]" for number, name in enumerate(names)
    )
    strip = f"w={kept}:h=ih" if axis == "h" else f"w=iw:h={kept}"
    whole = f"w={length}:h=ih" if axis == "h" else f"w=iw:h={length}"
    return (
        f"crop={strip}:x=0:y=0:exact=1,split={copies}"
        f"{''.join(f'[{name}]' for name in names)};{flipped};"
        f"{joined}{axis}stack=inputs={copies},crop={whole}:x=0:y=0:exact=1"
    )


def _from_start(on: Canvas, axis: Axis, line: float) -> str:
    length = _length(on, axis)
    kept = max(1, round(line * length))
    return _folded(f"{on.instance}_{axis}", axis, length, kept)


def _from_end(on: Canvas, axis: Axis, line: float) -> str:
    length = _length(on, axis)
    kept = max(1, length - round(line * length))
    folded = _folded(f"{on.instance}_{axis}", axis, length, kept)
    return f"{axis}flip,{folded},{axis}flip"


def _reflected(on: Canvas, side: Side, line: float) -> str:
    match side:
        case "left":
            return _from_start(on, "h", line)
        case "right":
            return _from_end(on, "h", line)
        case "top":
            return _from_start(on, "v", line)
        case "bottom":
            return _from_end(on, "v", line)
        case "corners":
            return f"{_from_start(on, 'h', line)},{_from_start(on, 'v', line)}"


@effect(
    examples=[
        {"side": "left"},
        {"side": "corners"},
        {"side": "bottom", "line": 0.3},
        {"parts": 6},
        {"parts": 8, "turn": [{"at": 0, "value": 0}, {"at": 1, "value": 90}]},
    ],
    refuse_clashing_settings=_refuse_clashing_settings,
)
def mirror(
    on: Canvas,
    side: Annotated[
        Side | None,
        Field(
            description="The part that is kept and reflected over the rest: left "
            "(used when left out), right, top or bottom of the fold, or corners (the "
            "top-left, four ways). Not with parts."
        ),
    ] = None,
    line: Annotated[
        float | None,
        Field(
            ge=0.1,
            le=0.9,
            description="Where the fold is, from the left or top edge; 0.5 when left "
            "out. Where the reflection runs out it is reflected again. Not with parts.",
        ),
    ] = None,
    parts: Annotated[
        int | None,
        Field(
            ge=2,
            le=12,
            description="A kaleidoscope: this many equal wedges round x, y, each a "
            "mirror of its neighbour, instead of one fold. An even number. The wedge "
            "from the top, clockwise, is the shot itself.",
        ),
        AfterValidator(_closes_round),
    ] = None,
    turn: Annotated[
        Moving,
        TURN,
        Field(
            description="With parts: turn the wedges over the picture, in degrees, "
            "above 0 clockwise."
        ),
    ] = 0,
    x: Annotated[
        Fraction, Field(description="With parts: their centre, from the left edge.")
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="With parts: their centre, from the top edge.")
    ] = 0.5,
) -> str:
    """Reflect one part of the picture over the rest, or turn it into a kaleidoscope."""
    _refuse_clashing_settings({"side": side, "line": line, "parts": parts})
    shown = shown_frames(on)
    if not shown:
        return "null"
    if parts is not None:
        return _kaleidoscope(on, parts, turn, x, y)
    name = on.instance
    kept = _reflected(on, side or "left", 0.5 if line is None else line)
    return (
        f"split=2[{name}_whole][{name}_fold];"
        f"[{name}_fold]{kept}[{name}_mirrored];"
        f"[{name}_whole][{name}_mirrored]overlay=format=gbrp:{enabled_on(shown, on.fps)}"
    )
