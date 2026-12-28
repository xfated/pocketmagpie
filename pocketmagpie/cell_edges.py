from collections.abc import Iterator

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import colour
from pocketmagpie.collage import Cell, trimmed_to_shown
from pocketmagpie.cutouts import grown_matte, resized, smooth_edged
from pocketmagpie.effects.base import (
    Canvas,
    ObjectInShot,
    covered_frames,
    looped_still,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.effects.gate import Window, gate_mask, window_matte
from pocketmagpie.layers import cached_layer
from pocketmagpie.state import frame_at

VERSION = 1
SIGMAS_ACROSS_THE_FADE = 4
LEFT_AT_THE_BOX_EDGE = 0.0228

type Size = tuple[int, int]
type Mask = NDArray[np.uint8]


def cell_edge(
    on: Canvas, cell: Cell, size: Size, grown: float, seen: ObjectInShot | None
) -> str:
    fade = min(cell.soft * on.height * grown, min(size))
    if seen:
        return _object_edge(on, cell, size, fade, seen)
    if fade:
        return _soft_edge(on, cell, size, fade)
    if cell.round:
        return window_matte("cell-round", _box(size, cell, 0), size, on.fps, on.cache)
    return ""


def _box(size: Size, cell: Cell, fade: float) -> Window:
    width, height = size
    inwards = fade / 2
    corner = max(0.0, cell.round * min(size) / 2 - inwards)
    return Window(
        inwards, inwards, width - inwards, height - inwards, corner, 1, opacity=1
    )


def _faded(hard: Mask, fade: float) -> Mask:
    if fade < 1:
        return hard
    sigma = fade / SIGMAS_ACROSS_THE_FADE
    blurred = cv2.GaussianBlur(
        hard.astype(np.float32) / 255, (0, 0), sigma, borderType=cv2.BORDER_CONSTANT
    )
    clear, solid = LEFT_AT_THE_BOX_EDGE, 1 - LEFT_AT_THE_BOX_EDGE
    shown = np.clip((blurred - clear) / (solid - clear), 0, 1)
    return np.asarray(np.rint(shown * 255), np.uint8)


def _hard_box(size: Size, cell: Cell, fade: float) -> Mask:
    return np.asarray(255 - gate_mask(_box(size, cell, fade), size), np.uint8)


def _soft_edge(on: Canvas, cell: Cell, size: Size, fade: float) -> str:
    made = cached_layer(
        "cell-soft",
        [VERSION, size, cell.round, fade, on.fps],
        (_faded(_hard_box(size, cell, fade), fade).tobytes() for _ in range(1)),
        size,
        on.fps,
        on.cache,
    )
    return f"{colour.movie_filter(made)},{looped_still(on.fps)},format=gray"


def _object_edge(
    on: Canvas, cell: Cell, size: Size, fade: float, seen: ObjectInShot
) -> str:
    thing = cell.object
    assert thing
    first = frame_at(cell.lands, on.fps)
    made = cached_layer(
        "cell-object",
        [
            VERSION,
            size,
            cell.round,
            fade,
            on.fps,
            thing.grow,
            len(covered_frames(on)),
            seen.made_from,
        ],
        _object_frames(
            _hard_box(size, cell, fade),
            fade,
            thing.grow,
            (seen.matte(first + slot) for slot in range(len(covered_frames(on)))),
        ),
        size,
        on.fps,
        on.cache,
    )
    return ",".join(
        [
            colour.movie_filter(made),
            "format=gray",
            trimmed_to_shown(on),
            on_reel_time(on, shown_frames(on)),
        ]
    )


def _object_frames(
    box: Mask, fade: float, grow: float, mattes: Iterator[Mask | None]
) -> Iterator[bytes]:
    height, width = box.shape
    for matte in mattes:
        if matte is None:
            yield bytes(width * height)
            continue
        whole = grown_matte(resized(matte, (width, height)), grow)
        yield _faded(np.minimum(smooth_edged(whole), box), fade).tobytes()
