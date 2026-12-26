import math
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.insets import POSITION, ROTATION, SCALE, InsetBox
from pocketmagpie.keys import on_frames
from pocketmagpie.tilt import corner_tables, table_by_frame

Pixels = tuple[int, int]
PerFrame = NDArray[np.float64]

# `perspective` blends each pixel with up to two on either side.
CLEAR_PIXELS = 3
MOST_EDGE_PIXELS = 64
# On gray, `pad` paints black as 16 in ffmpeg 6.1.
READY_TO_PAD = "format=gbrp"


class Zoom(NamedTuple):
    box: InsetBox
    unscaled: Pixels
    drawn: Pixels
    frame_size: Pixels
    room: Pixels
    frames: range
    fps: float


def zoomed_onto_the_frame(zoom: Zoom, name: str) -> str:
    scale = on_frames(zoom.box.scale, zoom.fps, SCALE)
    scales = np.array([scale(frame) for frame in zoom.frames])
    enlarged = np.outer(scales, np.divide(zoom.unscaled, zoom.drawn))
    edge = min(
        MOST_EDGE_PIXELS,
        math.ceil(CLEAR_PIXELS / min(1, float(enlarged.min())) / 2) * 2,
    )
    padded = np.array(zoom.drawn) + 2 * edge
    # `perspective` doesn't blend what it skips, so a picture shown smaller than it is
    # drawn is made smaller first.
    before = np.minimum(padded, np.ceil(padded * enlarged / 2) * 2)
    seen = np.array(zoom.frame_size) + 2 * np.array(zoom.room)
    canvas = np.maximum(seen, before.max(axis=0) + 2 * CLEAR_PIXELS)
    corners = _corners(zoom, before, before / (padded * enlarged), canvas)

    pad = f"pad={padded[0]}:{padded[1]}:{edge}:{edge}"
    carried_on = f"fillborders={edge}:{edge}:{edge}:{edge}:mode=smear"
    shrunk = "" if (before == padded).all() else f",{_sized(before, zoom.fps)}"
    return (
        f",format=gbrap,split[{name}_solid][{name}_clear];"
        f"[{name}_clear]alphaextract,{READY_TO_PAD},{pad}:black[{name}_alpha];"
        f"[{name}_solid]format=gbrp,{pad},{carried_on}[{name}_wide];"
        f"[{name}_wide][{name}_alpha]alphamerge{shrunk}"
        f",pad={canvas[0]:.0f}:{canvas[1]:.0f}:{CLEAR_PIXELS}:{CLEAR_PIXELS}"
        ":black@0:eval=frame"
        f",perspective={corner_tables(corners, decimals=5)}"
        ":interpolation=cubic:eval=frame"
        f",crop={seen[0]}:{seen[1]}:0:0"
    )


def _sized(sizes: PerFrame, fps: float) -> str:
    # `n` of `scale` counts from 0 in ffmpeg 6.1 and from 1 in 8.0.
    counter = f"round(t*{fps})"
    wide, high = (
        table_by_frame([f"{edge:.0f}" for edge in edges], counter, first=0)
        for edges in sizes.T
    )
    return f"scale=w='{wide}':h='{high}':eval=frame:flags=bicubic"


def _corners(
    zoom: Zoom, before: PerFrame, per_pixel: PerFrame, canvas: PerFrame
) -> list[list[float]]:
    box, (wide, high) = zoom.box, canvas
    across, down = (on_frames(keys, zoom.fps, POSITION) for keys in (box.x, box.y))
    rotation = on_frames(box.rotation, zoom.fps, ROTATION)
    # `perspective` takes the source of the first pixel's middle, not its edge.
    pixels = np.array([(0, 0), (wide, 0), (0, high), (wide, high)]) + 0.5

    def on(number: int, frame: int) -> list[float]:
        centre = np.multiply(zoom.frame_size, (across(frame), down(frame))) + zoom.room
        turn = math.radians(rotation(frame))
        turned_back = np.array(
            [[math.cos(turn), -math.sin(turn)], [math.sin(turn), math.cos(turn)]]
        )
        found = (pixels - centre) @ turned_back * per_pixel[number]
        placed: list[float] = (
            (found + before[number] / 2 - 0.5 + CLEAR_PIXELS).flatten().tolist()
        )
        return placed

    return [on(number, frame) for number, frame in enumerate(zoom.frames)]
