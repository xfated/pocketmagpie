from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, enabled_on, shown_frames

Side = Literal["left", "right", "top", "bottom", "corners"]
Axis = Literal["h", "v"]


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
    ]
)
def mirror(
    on: Canvas,
    side: Annotated[
        Side,
        Field(
            description="The part that is kept and reflected over the rest: left, "
            "right, top or bottom of the fold, or corners (the top-left, four ways)."
        ),
    ] = "left",
    line: Annotated[
        float,
        Field(
            ge=0.1,
            le=0.9,
            description="Where the fold is, from the left or top edge. Where the "
            "reflection runs out it is reflected again.",
        ),
    ] = 0.5,
) -> str:
    """Reflect one part of the picture over the rest."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    name = on.instance
    return (
        f"split=2[{name}_whole][{name}_fold];"
        f"[{name}_fold]{_reflected(on, side, line)}[{name}_mirrored];"
        f"[{name}_whole][{name}_mirrored]overlay=format=gbrp:{enabled_on(shown, on.fps)}"
    )
