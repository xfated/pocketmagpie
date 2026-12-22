from itertools import pairwise
from typing import Annotated

from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    FINE_TIME_BASE,
    Colour,
    Fraction,
    colour_channels,
    looped_still,
)
from pocketmagpie.layers.noise import (
    InFromTheEdges,
    Ramp,
    Toward,
    noise_table,
    plane_width,
)
from pocketmagpie.order import Seed
from pocketmagpie.state import Seconds
from pocketmagpie.transitions.base import Window, cut_frame, transition
from pocketmagpie.transitions.cut import first_then_next
from pocketmagpie.transitions.dip import hold_frames

ROWS = 270
DRIFT_ROWS = 60
DETAIL = 0.6
# Picked by eye on 540x960 travel footage, until it read as a film burn.
RAMP_SPREAD, DIRECTED_SPREAD = 0.45, 0.3
DRIFTING_SHARE = 0.3
HEAT_WIDTH = 0.9
GLOW = 0.012


def _ramp_stops(colour: str) -> list[tuple[float, list[float]]]:
    own = [level / 255 for level in colour_channels(colour)]

    def lighter(times: float) -> list[float]:
        return [1 - (1 - share) ** times for share in own]

    return [
        (0.0, [0.0, 0.0, 0.0]),
        (0.3, [share * 0.75 for share in own]),
        (0.55, own),
        (0.75, lighter(3)),
        (0.9, lighter(9)),
        (1.0, [1.0, 1.0, 1.0]),
    ]


def _piecewise(stops: list[tuple[float, float]]) -> str:
    text = f"{stops[-1][1] * 255:.3f}"
    for (low, at_low), (high, at_high) in reversed(list(pairwise(stops))):
        rise = (at_high - at_low) * 255 / ((high - low) * 255)
        line = f"{at_low * 255:.3f}+(val-{low * 255:.3f})*{rise:.6f}"
        text = f"if(lt(val,{high * 255:.3f}),{line},{text})"
    return text


def _coloured(colour: str) -> str:
    stops = _ramp_stops(colour)
    planes = ":".join(
        f"{plane}='{_piecewise([(at, shades[channel]) for at, shades in stops])}'"
        for channel, plane in enumerate("rgb")
    )
    return f"lutrgb={planes}"


def _level(on: Window, hold: Seconds, cover: float) -> str:
    here = cut_frame(on.frames)
    before, after = hold_frames(hold, on.fps, here, on.frames - here)
    rise = f"clip(N/{max(here - 1 - before, 1)},0,1)"
    fall = f"clip(({on.frames - 1}-N)/{max(on.frames - here - 1 - after, 1)},0,1)"
    peak = (cover + HEAT_WIDTH) / (1 + HEAT_WIDTH)
    return f"{peak:.6f}*st(0,min({rise},{fall}))*ld(0)*(3-2*ld(0))"


def _still(on: Window, table: str, rows: int, label: str) -> str:
    return (
        f"{table},format=gray16le,scale={plane_width(on.width, on.height, ROWS)}:{rows},"
        f"{looped_still(on.fps)},trim=end_frame={on.frames}[{label}]"
    )


@transition(
    examples=[{}, {"angle": 0, "size": 0.5}, {"cover": 0.5, "seed": 3}],
    needs_overlap=False,
    length=0.8,
)
def burn(
    on: Window,
    colour: Annotated[
        Colour,
        Field(description="The outer heat; the core goes lighter, then white."),
    ] = "#ff4a10",
    size: Annotated[
        float,
        Field(ge=0.05, le=1, description="The largest blobs, of the height."),
    ] = 0.35,
    angle: Annotated[
        float | None,
        Field(
            ge=0,
            le=360,
            description="Degrees, clockwise, of the side the heat comes from: 0 is "
            "the right, 90 the bottom. Left out: from all the edges.",
        ),
    ] = None,
    cover: Annotated[
        Fraction,
        Field(
            description="How much of the frame is white-hot at the cut. 1 hides the "
            "cut; lower lets it show through the light."
        ),
    ] = 1,
    hold: Annotated[
        Seconds,
        Field(
            ge=0,
            le=10,
            description="Seconds the heat stays at its height around the cut, as "
            "part of the length; one too long is cut short.",
        ),
    ] = 0,
    seed: Seed = 0,
) -> str:
    """Film burn: heat grows in from the edges as blobs, covers the cut and dies away over the next shot. No overlap, so it has no align."""
    ramp: Ramp = InFromTheEdges() if angle is None else Toward(angle + 180)
    heat = noise_table(
        on.cache,
        on.width,
        on.height,
        size=size,
        detail=DETAIL,
        seed=seed,
        rows=ROWS,
        ramp=ramp,
        spread=RAMP_SPREAD if angle is None else DIRECTED_SPREAD,
    )
    drift = noise_table(
        on.cache,
        on.width,
        on.height + round(on.height * DRIFT_ROWS / ROWS),
        size=size * ROWS / (ROWS + DRIFT_ROWS) / 2,
        detail=DETAIL,
        seed=seed + 1,
        rows=ROWS + DRIFT_ROWS,
    )
    columns = plane_width(on.width, on.height, ROWS)
    moving = f"y='{DRIFT_ROWS}*n/{max(on.frames - 1, 1)}'"
    field = f"A*{1 - DRIFTING_SHARE}+B*{DRIFTING_SHARE}"
    glow = (
        f"format=gray,geq=lum='255*clip((({_level(on, hold, cover)})*{1 + HEAT_WIDTH}"
        f"-p(X,Y)/255)/{HEAT_WIDTH},0,1)',format=gbrp,"
        f"{_coloured(colour)},gblur=sigma={GLOW * ROWS:.3f},"
        f"scale={on.width}:{on.height}:flags=bilinear"
    )
    in_whole_frames = f"settb=1/{on.fps:.6f},setpts=N"
    return ";".join(
        [
            f"{first_then_next(on)},{FINE_TIME_BASE},setpts=N/({on.fps:.6f}*TB)[burn_shots]",
            _still(on, colours.movie_filter(heat), ROWS, "burn_heat"),
            _still(on, colours.movie_filter(drift), ROWS + DRIFT_ROWS, "burn_tall"),
            f"[burn_tall]crop=w={columns}:h={ROWS}:x=0:{moving}[burn_drift]",
            f"[burn_heat][burn_drift]blend=all_expr='{field}',{glow}[burn_light]",
            f"[burn_shots][burn_light]blend=all_mode=screen:shortest=1,{in_whole_frames}",
        ]
    )
