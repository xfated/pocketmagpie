import math
from functools import partial
from typing import Annotated, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    Fraction,
    Moving,
    covered_frames,
    effect,
    shown_at,
    shown_frames,
)
from pocketmagpie.keys import (
    Keyed,
    expression,
    first_value,
    on_frames,
    sendcmd_script,
)
from pocketmagpie.layers import smooth
from pocketmagpie.layers.bent import bent
from pocketmagpie.layers.cells import Grid, Plane

BULGE = Keyed(-1, 1)
FRINGE = Keyed(0, 0.05)
RIPPLE = Keyed(0, 1)
SWIRL = Keyed(-180, 180)
# How far the strongest ripple moves a point, as a part of one wave: with the fade in the
# middle, more than this folds the picture over itself.
RIPPLE_REACH = 0.12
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


def _while_shown(value: Moving, on: Canvas, bounds: Keyed) -> str:
    shown = shown_at(shown_frames(on), on.fps)
    return f"(({expression(value, on.fps, bounds)})*{shown})"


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


def _bulged(on: Canvas, bulge: Moving, x: float, y: float) -> str:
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


def _fringed(on: Canvas, fringe: Moving, x: float, y: float) -> str:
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


class Moment(NamedTuple):
    ripple: float
    swirl: float
    waves_gone: float


def _swirled_and_rippled(
    on: Canvas, wave: float, x: float, y: float, moment: Moment, grid: Grid
) -> tuple[Plane, Plane]:
    ripple, swirl, waves_gone = moment
    centre_x, centre_y = x * on.width, y * on.height
    across, down = grid.x - centre_x, grid.y - centre_y
    out = np.hypot(across, down)
    farthest = _farthest_corner(on, x, y, 1)
    turned = -math.radians(swirl) * np.clip(1 - out / farthest, 0, 1) ** 2
    crest = np.sin(2 * math.pi * (out / wave - waves_gone))
    moved = ripple * RIPPLE_REACH * wave * smooth(0, wave, out) * crest
    stretch = 1 + moved / np.maximum(out, 1e-6)
    cos, sin = np.cos(turned) * stretch, np.sin(turned) * stretch
    return (
        centre_x + across * cos - down * sin,
        centre_y + across * sin + down * cos,
    )


def _waved(
    on: Canvas,
    ripple: Moving,
    size: float,
    speed: float,
    swirl: Moving,
    x: float,
    y: float,
) -> str:
    ripple_on = on_frames(ripple, on.fps, RIPPLE)
    swirl_on = on_frames(swirl, on.fps, SWIRL)
    first = covered_frames(on).start

    def moment(frame: int) -> Moment:
        strength = ripple_on(frame)
        waves_gone = speed * (frame - first) / on.fps % 1 if strength else 0.0
        return Moment(strength, swirl_on(frame), waves_gone)

    moments = [moment(frame) for frame in shown_frames(on)]
    if not any(each.ripple or each.swirl for each in moments):
        return "null"
    wave = size * on.height
    sources = partial(_swirled_and_rippled, on, wave, x, y)
    return bent(on, moments, sources, ["lens", wave, x, y])


@effect(
    examples=[
        {"bulge": 0.6, "fringe": 0.02},
        {"bulge": -0.6, "x": 0.3, "y": 0.4},
        {"bulge": [{"at": 0, "value": 0.6}, {"at": 0.5, "value": 0}]},
        {"ripple": 0.7, "y": 0.6},
        {"swirl": [{"at": 0, "value": 150}, {"at": 0.8, "value": 0}]},
    ]
)
def lens(
    on: Canvas,
    bulge: Annotated[
        Moving,
        BULGE,
        Field(
            description="Above 0 bulges like a fisheye, below 0 pinches the edges inwards "
            "like a pincushion; 0 is flat. "
            "The corners are never left empty."
        ),
    ] = 0,
    fringe: Annotated[
        Moving,
        FRINGE,
        Field(
            description="Colour fringes: how far red and blue part at the left and "
            "right edge, as a part of the frame's width. None at the centre."
        ),
    ] = 0,
    ripple: Annotated[
        Moving,
        RIPPLE,
        Field(
            description="Rings of waves that run out from the centre, as on water: how "
            "strongly they bend the picture. 0 is still."
        ),
    ] = 0,
    ripple_size: Annotated[
        float,
        Field(
            ge=0.02,
            le=0.3,
            description="How long one wave of the ripple is, as a part of the frame's "
            "height.",
        ),
    ] = 0.1,
    ripple_speed: Annotated[
        float,
        Field(
            ge=0,
            le=3,
            description="How many waves of the ripple pass outwards a second. 0 "
            "leaves them standing.",
        ),
    ] = 1,
    swirl: Annotated[
        Moving,
        SWIRL,
        Field(
            description="Twist the picture round the centre, in degrees, above 0 "
            "clockwise: all of it in the middle, nothing at the farthest corner."
        ),
    ] = 0,
    x: Annotated[Fraction, Field(description="Centre, from the left edge.")] = 0.5,
    y: Annotated[Fraction, Field(description="Centre, from the top edge.")] = 0.5,
) -> str:
    """Bend the picture like a lens, ripple or swirl it, and part its colours towards
    the edges."""
    if not shown_frames(on):
        return "null"
    stages = []
    if ripple != 0 or swirl != 0:
        stages.append(_waved(on, ripple, ripple_size, ripple_speed, swirl, x, y))
    if bulge != 0:
        stages.append(_bulged(on, bulge, x, y))
    if fringe != 0:
        stages.append(_fringed(on, fringe, x, y))
    return ",".join(stages) or "null"
