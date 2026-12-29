import math
from collections.abc import Callable, Sequence
from typing import NamedTuple

from pocketmagpie.effects.base import (
    Canvas,
    on_reel_time,
    only_on_frames,
    shown_frames,
)
from pocketmagpie.layers import cached_layer
from pocketmagpie.layers.cells import (
    Grid,
    Plane,
    Wanted,
    as_levels,
    cells_of,
    grid_of,
    in_step,
    shown_planes,
)
from pocketmagpie.layers.noise import DEEPEST

VERSION = 1
# remap shows the nearest pixel only, so it reads a picture of twice the size.
OVERSAMPLED = 2
# A centre in the frame turns or bends nothing further out than this many long sides.
SIDES_BEFORE, SIDES_AFTER = 1.5, 2.5


class _Axis(NamedTuple):
    size: int
    offset: int
    levels_per_pixel: float


type Sources[Moment] = Callable[[Moment, Grid], tuple[Plane, Plane]]


def _axis(size: int, longest: int) -> _Axis:
    period = 2 * size
    offset = period * math.ceil(SIDES_BEFORE * longest / period)
    return _Axis(size, offset, DEEPEST / (offset + SIDES_AFTER * longest))


def _stored(at: Plane, axis: _Axis) -> Plane:
    return (at + axis.offset) * axis.levels_per_pixel


# Positions are stored unmirrored and mirrored only here, so that enlarging the map does not
# round off its creases at the edges of the frame.
def _mirrored_into_the_picture(axis: _Axis) -> str:
    side = OVERSAMPLED * axis.size
    at = f"mod(val*{OVERSAMPLED / axis.levels_per_pixel:.9f},{2 * side})"
    return f"lut=c0='clip(floor({side}-abs({at}-{side})),0,{side - 1})'"


def bent[Moment](
    on: Canvas, moments: Sequence[Moment], sources: Sources[Moment], made_from: object
) -> str:
    shown = shown_frames(on)
    name = f"{on.instance}_bent"
    cells = cells_of(on)
    grid = grid_of(cells)
    longest = max(on.width, on.height)
    axes = [_axis(size, longest) for size in (on.width, on.height)]
    still = len(set(moments)) == 1

    def drawn(moment: Moment) -> bytes:
        return as_levels(
            [
                _stored(at, axis)
                for at, axis in zip(sources(moment, grid), axes, strict=True)
            ]
        )

    seen = moments[:1] if still else moments
    maps = cached_layer(
        "bent",
        [VERSION, on.width, on.height, on.fps, made_from, list(seen)],
        map(drawn, seen),
        (cells.columns, 2 * cells.rows),
        on.fps,
        on.cache,
        "gray16le",
    )
    wanted = [
        Wanted(f"{name}_{each}", OVERSAMPLED, _mirrored_into_the_picture(axis))
        for each, axis in zip("xy", axes, strict=True)
    ]
    large = f"{OVERSAMPLED * on.width}:{OVERSAMPLED * on.height}"
    chain = ";".join(
        [
            f"format=gbrp,{in_step(on)},scale={large}:flags=neighbor[{name}_large]",
            *shown_planes(on, maps, wanted),
            (
                f"[{name}_large][{name}_x][{name}_y]remap,"
                f"scale={on.width}:{on.height}:flags=area,format=gbrp,"
                f"{on_reel_time(on, shown)},fps={on.fps}:eof_action=pass"
            ),
        ]
    )
    return only_on_frames(on, shown, name, chain)
