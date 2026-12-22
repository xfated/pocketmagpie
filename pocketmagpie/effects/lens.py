import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import Canvas, effect, shown_frames
from pocketmagpie.keys import (
    Key,
    Keyed,
    expression,
    first_value,
    on_frames,
    sendcmd_script,
)

BULGE = Keyed(-1, 1)
FRINGE = Keyed(0, 0.05)
# A negative k1 stretches the corners by 1 / (1 + 3 * k1): at a third the picture folds over,
# and at 0.3 (ten times) the corners of real footage were visibly smeared.
PINCH_K1 = 0.2
NEWTON_STEPS = 5
# lenscorrection shifts its bilinear samples by half a pixel and rounds its centre to whole
# pixels, so a repeated border keeps the edge samples inside the picture.
BORDER = 3


def _farthest_corner(on: Canvas, x: float, y: float, unit: float) -> float:
    """lenscorrection measures its radius in half diagonals of what it is given."""
    across, down = max(x, 1 - x) * on.width, max(y, 1 - y) * on.height
    return max(1.0, math.hypot(across, down) / unit)


def _k1(bulge: float, corner: float) -> float:
    return (bulge if bulge > 0 else bulge * PINCH_K1) / corner**2


def _while_shown(value: float | list[Key], on: Canvas, bounds: Keyed) -> str:
    shown = shown_frames(on)
    first, stop = ((edge - 0.5) / on.fps for edge in (shown.start, shown.stop))
    return (
        f"(({expression(value, on.fps, bounds)})*gte(t,{first:.6f})*lt(t,{stop:.6f}))"
    )


def _zoom_until_corners_sample_corners(k1: str) -> str:
    step = "st(2,ld(2)-(ld(2)*ld(2)*(ld(2)-1)-ld(1))/(ld(2)*(3*ld(2)-2)))"
    return f"st(1,max(0,{k1}));st(2,1+ld(1));{';'.join([step] * NEWTON_STEPS)}"


def _zoomed(length: int, k1: str) -> str:
    return f"{_zoom_until_corners_sample_corners(k1)};if(gt(ld(1),0),ceil({length}*ld(2)),{length})"


def _scaled_to(name: str, on: Canvas, width: str, height: str, x: str, y: str) -> str:
    return (
        f"scale@{name}=w='{width}':h='{height}':eval=frame:flags=bilinear,"
        f"crop@{name}=w={on.width}:h={on.height}:x='{x}':y='{y}':exact=1,setsar=1"
    )


def _bulged(on: Canvas, bulge: float | list[Key], x: float, y: float) -> str:
    shown = shown_frames(on)
    name = f"lenscorrection@{on.instance}"
    wide, tall = on.width + 2 * BORDER, on.height + 2 * BORDER
    centre_x, centre_y = x * on.width + BORDER, y * on.height + BORDER
    corner = _farthest_corner(on, x, y, math.hypot(wide, tall) / 2)
    bulge_on = on_frames(bulge, on.fps, BULGE)
    k1 = _while_shown(bulge, on, BULGE)
    bent = (
        f"{name}=cx={centre_x / wide:.9f}:cy={centre_y / tall:.9f}"
        f":k1={_k1(first_value(bulge), corner):.6f}:i=bilinear:enable='gt(abs({k1}),0)'"
    )
    if isinstance(bulge, list):
        script = sendcmd_script(
            shown, on.fps, name, lambda frame: {"k1": _k1(bulge_on(frame), corner)}
        )
        bent = f"sendcmd=c='{script}',{bent}"
    width, height = _zoomed(wide, k1), _zoomed(tall, k1)
    across = f"floor({centre_x:.6f}*({width})/{wide}-{x * on.width:.6f}+0.5)"
    down = f"floor({centre_y:.6f}*({height})/{tall}-{y * on.height:.6f}+0.5)"
    bordered = (
        f"pad={wide}:{tall}:{BORDER}:{BORDER},fillborders="
        f"{BORDER}:{BORDER}:{BORDER}:{BORDER}:mode=smear"
    )
    return (
        f"{bordered},{bent},{_scaled_to(on.instance, on, width, height, across, down)}"
    )


def _grown(length: int, fringe: str, share: float) -> str:
    return f"{length}+2*floor({length}*{share}*{fringe}+0.5)"


def _fringed(on: Canvas, fringe: float | list[Key], x: float, y: float) -> str:
    name = on.instance
    spread = _while_shown(fringe, on, FRINGE)

    def outwards(plane: str, share: float) -> str:
        width, height = (
            _grown(length, spread, share) for length in (on.width, on.height)
        )
        across = f"{x:.6f}*({width}-{on.width})"
        down = f"{y:.6f}*({height}-{on.height})"
        scaled = _scaled_to(f"{plane}_{name}", on, width, height, across, down)
        return f"[{plane}_{name}]{scaled}[{plane}_{name}_out]"

    return (
        f"format=gbrp,extractplanes=r+g+b[r_{name}][g_{name}][b_{name}];"
        f"{outwards('r', 1)};{outwards('g', 0.5)};[b_{name}]setsar=1[b_{name}_out];"
        f"[g_{name}_out][b_{name}_out][r_{name}_out]"
        "mergeplanes=format=gbrp:map0s=0:map1s=1:map2s=2,setsar=1"
    )


@effect(
    examples=[
        {"bulge": 0.6, "fringe": 0.02},
        {"bulge": -0.6, "x": 0.3, "y": 0.4},
        {"bulge": [{"at": 0, "value": 0.6}, {"at": 0.5, "value": 0}]},
    ]
)
def lens(
    on: Canvas,
    bulge: Annotated[
        float | list[Key],
        BULGE,
        Field(
            description="Above 0 bulges like a fisheye, below 0 pinches the edges inwards "
            "like a pincushion; 0 is flat. "
            "The corners are never left empty."
        ),
    ] = 0,
    fringe: Annotated[
        float | list[Key],
        FRINGE,
        Field(
            description="Colour fringes: how far red and blue part at the left and "
            "right edge, as a part of the frame's width. None at the centre."
        ),
    ] = 0,
    x: Annotated[
        float, Field(ge=0, le=1, description="Centre, from the left edge.")
    ] = 0.5,
    y: Annotated[
        float, Field(ge=0, le=1, description="Centre, from the top edge.")
    ] = 0.5,
) -> str:
    """Bend the picture like a lens, and part its colours towards the edges."""
    if not shown_frames(on):
        return "null"
    stages = []
    if bulge != 0:
        stages.append(_bulged(on, bulge, x, y))
    if fringe != 0:
        stages.append(_fringed(on, fringe, x, y))
    return ",".join(stages) or "null"
