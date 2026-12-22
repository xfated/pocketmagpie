from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie import colour
from pocketmagpie.state import refuse_links, short_fingerprint
from pocketmagpie.tools import encode_frames
from pocketmagpie.transitions.base import Window

WARP_VERSION = 1
MAP_ROWS = 640
MARGIN_CELLS = 2
# remap shows the nearest pixel only, so it runs on shots of twice the size.
OVERSAMPLED = 2
SHARP_WITHIN_PIXELS = 0.5
DEEPEST = 65535

Plane = NDArray[np.float64]


class Grid(NamedTuple):
    x: Plane
    y: Plane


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


class _Cells(NamedTuple):
    pixels: int
    columns: int
    rows: int


def _cells(on: Window) -> _Cells:
    pixels = max(1, round(on.height / MAP_ROWS))
    columns, rows = (
        -(-side // pixels) + 2 * MARGIN_CELLS for side in (on.width, on.height)
    )
    return _Cells(pixels, columns, rows)


def _grid(cells: _Cells) -> Grid:
    down, across = np.mgrid[0 : cells.rows, 0 : cells.columns].astype(float)
    x, y = ((at + 0.5 - MARGIN_CELLS) * cells.pixels for at in (across, down))
    return Grid(x, y)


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


def _planes(picture: Picture, grid: Grid, on: Window) -> bytes:
    empty = np.zeros_like(picture.over_share)
    shade = empty if picture.shade is None else picture.shade
    shine = empty if picture.shine is None else picture.shine
    kept = (_untouched(picture, shot, grid) for shot in ("before", "next"))
    shares = (picture.over_share, shade, shine, *kept)
    parts = (np.clip(each, 0, 1) * DEEPEST for each in shares)
    stacked = np.concatenate(
        [*_pointing(picture.under, on), *_pointing(picture.over, on), *parts]
    )
    return np.round(stacked).astype("<u2").tobytes()


PLANES = (
    "under_x",
    "under_y",
    "over_x",
    "over_y",
    "share",
    "shade",
    "shine",
    "kept_a",
    "kept_b",
)


def _written(on: Window, name: str, made_from: list[Any], draw: Draw) -> Path:
    cells = _cells(on)
    wanted = [WARP_VERSION, name, on.width, on.height, on.fps, on.frames, made_from]
    output = on.cache / "mattes" / f"{name}-{short_fingerprint(wanted, 24)}.mkv"
    refuse_links(output)
    if output.exists():
        return output
    output.parent.mkdir(parents=True, exist_ok=True)
    grid = _grid(cells)
    frames = (_planes(draw(grid, number), grid, on) for number in range(on.frames))
    size = (cells.columns, cells.rows * len(PLANES))
    encode_frames(frames, size, on.fps, output, "gray16le")
    return output


def _plane(number: int, cells: _Cells, on: Window, enlarged: int) -> str:
    each = cells.pixels * enlarged
    margin = MARGIN_CELLS * each
    return (
        f"crop=iw:{cells.rows}:0:{number * cells.rows},"
        f"scale={cells.columns * each}:{cells.rows * each}:flags=bilinear,"
        f"crop={on.width * enlarged}:{on.height * enlarged}:{margin}:{margin}"
    )


def warped(on: Window, name: str, made_from: list[Any], draw: Draw) -> str:
    cells = _cells(on)
    written = _written(on, name, made_from, draw)
    large = f"scale={on.width * OVERSAMPLED}:{on.height * OVERSAMPLED}:flags=bicubic"
    to_pixels = f"lut=c0='val/{_levels_per_pixel(on)}'"
    split = "".join(f"[{plane}_cells]" for plane in PLANES)
    # The filters pair frames by time, and the file's own clock counts whole milliseconds.
    in_step = f"settb=AVTB,setpts=N/({on.fps}*TB)"
    maps = (
        f"{colour.movie_filter(written)},format=gray16le,{in_step},"
        f"split={len(PLANES)}{split}"
    )
    chains = [
        f"[a]{in_step},split=2[a_to_warp][a_plain]",
        f"[b]{in_step},split=2[b_to_warp][b_plain]",
        f"[a_to_warp]{large}[a_large]",
        f"[b_to_warp]{large}[b_large]",
        "[a_large][b_large]hstack,split=2[both_under][both_over]",
        maps,
    ]
    for number, plane in enumerate(PLANES):
        points = plane.endswith(("_x", "_y"))
        enlarged = OVERSAMPLED if points or plane == "share" else 1
        level = to_pixels if points else "format=gray,format=gbrp"
        chains.append(
            f"[{plane}_cells]{_plane(number, cells, on, enlarged)},{level}[{plane}]"
        )
    chains += [
        f"[both_{look}][{look}_x][{look}_y]remap=format=color[{look}]"
        for look in ("under", "over")
    ]
    chains += [
        f"[under][over][share]maskedmerge,scale={on.width}:{on.height}:flags=area[drawn]",
        "[drawn][a_plain][kept_a]maskedmerge[with_a]",
        "[with_a][b_plain][kept_b]maskedmerge[plain]",
        "[shade]negate[light]",
        "[plain][light]blend=all_mode=multiply:shortest=1[shaded]",
        "[shaded][shine]blend=all_mode=screen:shortest=1,format=gbrp",
    ]
    return ";".join(chains)
