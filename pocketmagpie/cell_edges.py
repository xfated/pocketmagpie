from collections.abc import Iterator

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import colour
from pocketmagpie.collage import Cell, trimmed_to_shown
from pocketmagpie.compose import even_up
from pocketmagpie.cutouts import grown_matte, resized, smooth_edged
from pocketmagpie.effects.base import (
    Canvas,
    ObjectInShot,
    covered_frames,
    looped_still,
    on_reel_time,
    shown_frames,
    stating_its_size_for_the_memory_count,
)
from pocketmagpie.effects.gate import MASK_VERSION, Window, gate_mask
from pocketmagpie.framing import Box
from pocketmagpie.layers import cached_layer
from pocketmagpie.state import frame_at

VERSION = 2
MOST_FADED = 0.45
SIGMAS_ACROSS_THE_FADE = 4
LEFT_AT_THE_BOX_EDGE = 0.0228

type Size = tuple[int, int]
type Mask = NDArray[np.uint8]


def cell_edge(
    on: Canvas, cell: Cell, size: Size, grown: float, seen: ObjectInShot | None
) -> str:
    fade = min(cell.soft * on.height * grown, MOST_FADED * min(size))
    if seen:
        return _object_edge(on, cell, size, fade, seen)
    if fade or cell.round:
        return _soft_edge(on, cell, size, fade)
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
        [VERSION, MASK_VERSION, size, cell.round, fade, on.fps],
        [_faded(_hard_box(size, cell, fade), fade).tobytes()],
        size,
        on.fps,
        on.cache,
    )
    width, height = size
    sized = stating_its_size_for_the_memory_count(width, height)
    held = f"{sized},{looped_still(on.fps)},format=gray"
    return f"{colour.movie_filter(made)},{held}"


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
            MASK_VERSION,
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
            seen.region,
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
    box: Mask, region: Box, fade: float, grow: float, mattes: Iterator[Mask | None]
) -> Iterator[bytes]:
    height, width = box.shape
    encoded = even_up(height), even_up(width)
    x, y, wide, high = region
    left, right = (min(max(round(edge), 0), encoded[1]) for edge in (x, x + wide))
    top, bottom = (min(max(round(edge), 0), encoded[0]) for edge in (y, y + high))
    for matte in mattes:
        if matte is None:
            yield bytes(width * height)
            continue
        placed = np.zeros(encoded, np.uint8)
        placed[top:bottom, left:right] = resized(matte, (right - left, bottom - top))
        whole = grown_matte(placed, grow)[:height, :width]
        yield _faded(np.minimum(smooth_edged(whole), box), fade).tobytes()
