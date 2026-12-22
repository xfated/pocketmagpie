from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, enabled_on, shown_frames

Side = Literal["left", "right", "top", "bottom", "corners"]


def _folded(label: str, axis: Literal["h", "v"], length: int, kept: int) -> str:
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


def _from_start(label: str, axis: Literal["h", "v"], length: int, line: float) -> str:
    return _folded(f"{label}_{axis}", axis, length, max(1, round(line * length)))


def _from_end(label: str, axis: Literal["h", "v"], length: int, line: float) -> str:
    kept = max(1, length - round(line * length))
    return f"{axis}flip,{_folded(f'{label}_{axis}', axis, length, kept)},{axis}flip"


def _reflected(on: Canvas, side: Side, line: float) -> str:
    across: tuple[str, Literal["h"], int, float] = (on.instance, "h", on.width, line)
    down: tuple[str, Literal["v"], int, float] = (on.instance, "v", on.height, line)
    match side:
        case "left":
            return _from_start(*across)
        case "right":
            return _from_end(*across)
        case "top":
            return _from_start(*down)
        case "bottom":
            return _from_end(*down)
        case "corners":
            return f"{_from_start(*across)},{_from_start(*down)}"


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
        f"split=2[{name}_keep][{name}_fold];"
        f"[{name}_fold]{_reflected(on, side, line)}[{name}_mirrored];"
        f"[{name}_keep][{name}_mirrored]overlay=format=gbrp:{enabled_on(shown, on.fps)}"
    )
