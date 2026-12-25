from collections.abc import Callable, Sequence
from typing import Any, Literal, NamedTuple

import numpy as np

from pocketmagpie.effects.base import colour_channels
from pocketmagpie.layers.noise import DEEPEST
from pocketmagpie.layers.planes import Grid, Plane, Wanted, in_step, planes
from pocketmagpie.transitions.base import Window, in_whole_frames

# Luma of the next shot, picked on a balloon and a treeline against a sunrise sky.
DARK_FULLY, DARK_NOT_AT_ALL = 32, 56
WHITE_FROM_LEVEL, WHITE_AT_MOST = 190, 0.97
# remap shows the nearest pixel only, so it runs on shots of twice the size.
OVERSAMPLED = 2
SHARP_WITHIN_PIXELS = 0.5


type Side = Literal["before", "next"]


class Look(NamedTuple):
    shot: Side
    x: Plane
    y: Plane


class Picture(NamedTuple):
    under: Look
    over: Look
    over_share: Plane
    shade: Plane | None = None
    shine: Plane | None = None
    shine_hidden_by_dark: Plane | None = None


type Draw = Callable[[Grid, int], Picture]


def _mirrored(at: Plane, size: int) -> Plane:
    once = np.abs(at)
    if once.max() > 2 * size:
        once = np.mod(at, 2 * size)
    folded: Plane = size - np.abs(once - size)
    return folded


def _levels_per_pixel(on: Window) -> int:
    return DEEPEST // (2 * OVERSAMPLED * max(on.width, on.height))


def pointing(look: Look, on: Window) -> tuple[Plane, Plane]:
    beside = on.width if look.shot == "next" else 0
    levels = _levels_per_pixel(on)

    def pixel(at: Plane, size: int) -> Plane:
        inside = _mirrored(at, size) * OVERSAMPLED - 0.5
        return np.clip(inside, 0, size * OVERSAMPLED - 1)

    across = pixel(look.x, on.width) + beside * OVERSAMPLED
    return across * levels, pixel(look.y, on.height) * levels


def unbent(look: Look, grid: Grid) -> Plane:
    moved = np.hypot(look.x - grid.x, look.y - grid.y)
    share: Plane = np.clip(1 - moved / SHARP_WITHIN_PIXELS, 0, 1)
    return share


def _untouched(picture: Picture, grid: Grid) -> tuple[Plane, Plane]:
    over = np.clip(picture.over_share, 0, 1)
    shares = ((picture.under, 1 - over), (picture.over, over))
    sharp = np.ones_like(grid.x)
    for look, share in shares:
        sharp = np.where(share > 0, np.minimum(sharp, unbent(look, grid)), sharp)
    before, after = (
        sharp * sum(share for look, share in shares if look.shot == shot)
        for shot in ("before", "next")
    )
    return before, after


def _levels(
    picture: Picture, grid: Grid, on: Window, hides_in_dark: bool
) -> Sequence[Plane]:
    empty = np.zeros_like(grid.x)
    shade = empty if picture.shade is None else picture.shade
    shine = empty if picture.shine is None else picture.shine
    before, after = _untouched(picture, grid)
    left_by_after = np.maximum(1 - after, 1 / DEEPEST)
    hidden = picture.shine_hidden_by_dark
    return [
        *([(empty if hidden is None else hidden) * DEEPEST] if hides_in_dark else []),
        *pointing(picture.under, on),
        *pointing(picture.over, on),
        *(
            each * DEEPEST
            for each in (
                picture.over_share,
                shade,
                shine,
                before / left_by_after,
                after,
            )
        ),
    ]


def directions(on: Window, *looks: str) -> list[Wanted]:
    pixels = f"lut=c0='val/{_levels_per_pixel(on)}'"
    return [
        Wanted(f"{look}_{axis}", OVERSAMPLED, pixels) for look in looks for axis in "xy"
    ]


def remapped(on: Window, *looks: str) -> list[str]:
    large = f"scale={on.width * OVERSAMPLED}:{on.height * OVERSAMPLED}:flags=bicubic"
    both = "".join(f"[both_{look}]" for look in looks)
    return [
        f"[a_to_warp]{large}[a_large]",
        f"[b_to_warp]{large}[b_large]",
        f"[a_large][b_large]hstack,split={len(looks)}{both}",
        *(
            f"[both_{look}][{look}_x][{look}_y]remap=format=color[{look}]"
            for look in looks
        ),
    ]


def _wanted(on: Window, hides_in_dark: bool) -> list[Wanted]:
    return [
        *([Wanted("hidden")] if hides_in_dark else []),
        *directions(on, "under", "over"),
        Wanted("share", OVERSAMPLED),
        *(Wanted(each) for each in ("shade", "shine", "kept_a", "kept_b")),
    ]


def _light_left(shade_colour: str) -> str:
    return ":".join(
        f"{plane}='255-val*{1 - level / 255:.6f}'"
        for plane, level in zip("rgb", colour_channels(shade_colour), strict=True)
    )


def _white_hot(colour: str) -> str:
    start = WHITE_FROM_LEVEL
    heat = f"pow(clip((val-{start})/{255 - start},0,1),2)"
    channels = colour_channels(colour)
    # pow(0, ...) stays 0, so a channel at 0 would never burn towards white.
    dimmest = 1 if any(channels) else 0
    return ":".join(
        f"{plane}='val*pow({max(level, dimmest) / 255:.6f},1-{WHITE_AT_MOST}*{heat})'"
        for plane, level in zip("rgb", channels, strict=True)
    )


def _without_what_dark_hides() -> list[str]:
    dark = (
        f"lut=c0='255*clip(({DARK_NOT_AT_ALL}-val)/{DARK_NOT_AT_ALL - DARK_FULLY},0,1)'"
    )
    return [
        f"[b_to_darken]format=gray,{dark},format=gbrp[dark]",
        "[dark][hidden]blend=all_mode=multiply:shortest=1[taken]",
        "[shine][taken]blend=all_mode=subtract:shortest=1[shine_left]",
    ]


def warped(
    on: Window,
    name: str,
    made_from: list[Any],
    draw: Draw,
    shade_colour: str = "#000000",
    shine_colour: str | None = None,
    hides_in_dark: bool = False,
) -> str:
    shine = "shine_left" if hides_in_dark else "shine"
    next_copies = (
        "split=3[b_to_warp][b_plain][b_to_darken]"
        if hides_in_dark
        else "split=2[b_to_warp][b_plain]"
    )
    chains = [
        f"[a]{in_step(on)},split=2[a_to_warp][a_plain]",
        f"[b]{in_step(on)},{next_copies}",
        *planes(
            on,
            name,
            made_from,
            _wanted(on, hides_in_dark),
            lambda grid, frame: _levels(draw(grid, frame), grid, on, hides_in_dark),
        ),
        *remapped(on, "under", "over"),
        f"[under][over][share]maskedmerge,scale={on.width}:{on.height}:flags=area[drawn]",
        "[drawn][a_plain][kept_a]maskedmerge[with_a]",
        "[with_a][b_plain][kept_b]maskedmerge[plain]",
        f"[shade]lutrgb={_light_left(shade_colour)}[light]",
        "[plain][light]blend=all_mode=multiply:shortest=1[shaded]",
        *(_without_what_dark_hides() if hides_in_dark else []),
        *(
            [f"[{shine}]lutrgb={_white_hot(shine_colour)}[shine_tinted]"]
            if shine_colour
            else []
        ),
        f"[shaded][{'shine_tinted' if shine_colour else shine}]"
        "blend=all_mode=screen:shortest=1,format=gbrp," + in_whole_frames(on.fps),
    ]
    return ";".join(chains)
