from collections.abc import Callable, Sequence
from typing import Any, Literal, NamedTuple

import numpy as np

from pocketmagpie.effects.base import colour_channels
from pocketmagpie.layers.planes import DEEPEST, Grid, Plane, Wanted, in_step, planes
from pocketmagpie.transitions.base import Window

# remap shows the nearest pixel only, so it runs on shots of twice the size.
OVERSAMPLED = 2
SHARP_WITHIN_PIXELS = 0.5


class Look(NamedTuple):
    shot: Literal["before", "next"]
    x: Plane
    y: Plane


class Picture(NamedTuple):
    under: Look
    over: Look
    over_share: Plane
    shade: Plane | None = None
    shine: Plane | None = None


type Draw = Callable[[Grid, int], Picture]


def mirrored(at: Plane, size: int) -> Plane:
    folded: Plane = size - np.abs(np.mod(at, 2 * size) - size)
    return folded


def _levels_per_pixel(on: Window) -> int:
    return DEEPEST // (2 * OVERSAMPLED * max(on.width, on.height))


def _pointing(look: Look, on: Window) -> tuple[Plane, Plane]:
    beside = on.width if look.shot == "next" else 0
    levels = _levels_per_pixel(on)

    def pixel(at: Plane, size: int) -> Plane:
        inside = mirrored(at, size) * OVERSAMPLED - 0.5
        return np.clip(inside, 0, size * OVERSAMPLED - 1)

    across = pixel(look.x, on.width) + beside * OVERSAMPLED
    return across * levels, pixel(look.y, on.height) * levels


def _untouched(picture: Picture, shot: str, grid: Grid) -> Plane:
    kept = np.zeros_like(grid.x)
    for look, share in (
        (picture.under, 1 - picture.over_share),
        (picture.over, picture.over_share),
    ):
        if look.shot == shot:
            moved = np.hypot(look.x - grid.x, look.y - grid.y)
            kept += np.clip(1 - moved / SHARP_WITHIN_PIXELS, 0, 1) * np.clip(
                share, 0, 1
            )
    return kept


def _levels(picture: Picture, grid: Grid, on: Window) -> Sequence[Plane]:
    empty = np.zeros_like(grid.x)
    shade = empty if picture.shade is None else picture.shade
    shine = empty if picture.shine is None else picture.shine
    kept = (_untouched(picture, shot, grid) for shot in ("before", "next"))
    return [
        *_pointing(picture.under, on),
        *_pointing(picture.over, on),
        *(each * DEEPEST for each in (picture.over_share, shade, shine, *kept)),
    ]


def _wanted(on: Window) -> list[Wanted]:
    pixels = f"lut=c0='val/{_levels_per_pixel(on)}'"
    return [
        *(
            Wanted(each, OVERSAMPLED, pixels)
            for each in ("under_x", "under_y", "over_x", "over_y")
        ),
        Wanted("share", OVERSAMPLED),
        *(Wanted(each) for each in ("shade", "shine", "kept_a", "kept_b")),
    ]


def _light_left(shade_colour: str) -> str:
    return ":".join(
        f"{plane}='255-val*{1 - level / 255:.6f}'"
        for plane, level in zip("rgb", colour_channels(shade_colour), strict=True)
    )


def warped(
    on: Window,
    name: str,
    made_from: list[Any],
    draw: Draw,
    shade_colour: str = "#000000",
) -> str:
    large = f"scale={on.width * OVERSAMPLED}:{on.height * OVERSAMPLED}:flags=bicubic"
    chains = [
        f"[a]{in_step(on)},split=2[a_to_warp][a_plain]",
        f"[b]{in_step(on)},split=2[b_to_warp][b_plain]",
        f"[a_to_warp]{large}[a_large]",
        f"[b_to_warp]{large}[b_large]",
        "[a_large][b_large]hstack,split=2[both_under][both_over]",
        *planes(
            on,
            name,
            made_from,
            _wanted(on),
            lambda grid, frame: _levels(draw(grid, frame), grid, on),
        ),
        *(
            f"[both_{look}][{look}_x][{look}_y]remap=format=color[{look}]"
            for look in ("under", "over")
        ),
        f"[under][over][share]maskedmerge,scale={on.width}:{on.height}:flags=area[drawn]",
        "[drawn][a_plain][kept_a]maskedmerge[with_a]",
        "[with_a][b_plain][kept_b]maskedmerge[plain]",
        f"[shade]lutrgb={_light_left(shade_colour)}[light]",
        "[plain][light]blend=all_mode=multiply:shortest=1[shaded]",
        "[shaded][shine]blend=all_mode=screen:shortest=1,format=gbrp",
    ]
    return ";".join(chains)
