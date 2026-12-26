import math
from typing import NamedTuple

import numpy as np

from pocketmagpie.insets import POSITION, ROTATION, SCALE, InsetBox
from pocketmagpie.keys import on_frames
from pocketmagpie.tilt import table_by_frame

Pixels = tuple[int, int]

# `perspective` blends each pixel with up to two on either side.
CLEAR_PIXELS = 3


class Zoom(NamedTuple):
    box: InsetBox
    unscaled: Pixels
    drawn: Pixels
    frame_size: Pixels
    room: Pixels
    frames: range
    fps: float

    def filters(self, name: str) -> str:
        edge = self._clear_edge
        wide, high = (length + 2 * edge for length in self.drawn)
        padded = f"pad={wide}:{high}:{edge}:{edge}"
        carried_on = f"fillborders={edge}:{edge}:{edge}:{edge}:mode=smear"
        canvas_wide, canvas_high = self._canvas
        seen_wide, seen_high = self.seen
        return (
            f",format=gbrap,split[{name}_solid][{name}_clear];"
            f"[{name}_clear]alphaextract,{padded}:black[{name}_alpha];"
            f"[{name}_solid]format=gbrp,{padded},{carried_on}[{name}_wide];"
            f"[{name}_wide][{name}_alpha]alphamerge{self._shrunk}"
            f",pad={canvas_wide}:{canvas_high}:0:0:black@0:eval=frame"
            f",perspective={self._corners}:interpolation=cubic:eval=frame"
            f",crop={seen_wide}:{seen_high}:0:0"
        )

    @property
    def seen(self) -> Pixels:
        wide, high = (
            edge + 2 * room
            for edge, room in zip(self.frame_size, self.room, strict=True)
        )
        return wide, high

    def _enlarged(self, frame: int) -> tuple[float, float]:
        scale = on_frames(self.box.scale, self.fps, SCALE)(frame)
        wide, high = (
            edge * scale / drawn
            for edge, drawn in zip(self.unscaled, self.drawn, strict=True)
        )
        return wide, high

    @property
    def _clear_edge(self) -> int:
        smallest = min(1, *(min(self._enlarged(frame)) for frame in self.frames))
        return math.ceil(CLEAR_PIXELS / smallest / 2) * 2

    # `perspective` doesn't blend what it skips, so a picture shown smaller than it is
    # drawn is made smaller first.
    def _size_before_the_zoom(self, frame: int) -> Pixels:
        wide, high = (
            min(whole, math.ceil(whole * enlarged / 2) * 2)
            for whole, enlarged in zip(
                (edge + 2 * self._clear_edge for edge in self.drawn),
                self._enlarged(frame),
                strict=True,
            )
        )
        return wide, high

    @property
    def _shrunk(self) -> str:
        sizes = [self._size_before_the_zoom(frame) for frame in self.frames]
        whole = tuple(edge + 2 * self._clear_edge for edge in self.drawn)
        if all(size == whole for size in sizes):
            return ""
        # `n` of `scale` counts from 0 in ffmpeg 6.1 and from 1 in 8.0.
        counter = f"round(t*{self.fps})"
        wide, high = (
            table_by_frame([str(edge) for edge in edges], counter, first=0)
            for edges in zip(*sizes, strict=True)
        )
        return f",scale=w='{wide}':h='{high}':eval=frame:flags=bicubic"

    @property
    def _canvas(self) -> Pixels:
        sizes = [self._size_before_the_zoom(frame) for frame in self.frames]
        wide, high = (max(edges) for edges in zip(self.seen, *sizes, strict=True))
        return wide, high

    @property
    def _corners(self) -> str:
        on_each = [self._corners_on(frame) for frame in self.frames]
        names = [f"{axis}{number}" for number in range(4) for axis in "xy"]
        return ":".join(
            f"{name}='{table_by_frame([f'{value:.5f}' for value in values])}'"
            for name, values in zip(names, zip(*on_each, strict=True), strict=True)
        )

    def _corners_on(self, frame: int) -> list[float]:
        centre = [
            edge * on_frames(keys, self.fps, POSITION)(frame) + room
            for edge, keys, room in zip(
                self.frame_size, (self.box.x, self.box.y), self.room, strict=True
            )
        ]
        turn = math.radians(on_frames(self.box.rotation, self.fps, ROTATION)(frame))
        turned_back = np.array(
            [[math.cos(turn), math.sin(turn)], [-math.sin(turn), math.cos(turn)]]
        )
        before = np.array(self._size_before_the_zoom(frame))
        whole = np.array(self.drawn) + 2 * self._clear_edge
        per_pixel = before / (whole * self._enlarged(frame))
        wide, high = self._canvas
        # `perspective` takes the source of the first pixel's middle, not its edge.
        from_centre = np.array([(0, 0), (wide, 0), (0, high), (wide, high)]) + 0.5
        found = (from_centre - centre) @ turned_back.T * per_pixel + before / 2 - 0.5
        return [float(value) for value in found.flatten()]
