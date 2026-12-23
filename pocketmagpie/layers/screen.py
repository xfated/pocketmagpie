import math
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from itertools import batched
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import fonts
from pocketmagpie.colour import quote
from pocketmagpie.layers import (
    SUBPIXEL_BITS,
    cached_layer,
    drawn_once_while_held,
    paint_over,
    shape,
)
from pocketmagpie.layers.shape import Anchor, Form, Pose
from pocketmagpie.state import UserError
from pocketmagpie.tools import run_tool

VERSION = 1
SHADOW_OF_SIZE = 1 / 24
LEAST_FONT_PIXELS = 4
SHEET_PIXELS = 8_000_000
# A sheet's filters go to ffmpeg as one argument, and Linux allows 128 KB for one.
MOST_TEXTS_AT_ONCE = 200
# ffmpeg 6.1 refuses a picture once 8 * (width + 128) * (height + 128) passes 2**31.
LARGEST_PADDED_PIXELS = (2**31 - 1) // 8
WIDEST_LETTER = 1.2
CELL_HEIGHT = 2.5
BASELINE_IN_CELL = 1.6

Bgr = tuple[int, int, int]
Point = tuple[float, float]


class Solid(NamedTuple):
    form: Form
    pose: Pose
    colour: Bgr


class Polygon(NamedTuple):
    points: tuple[Point, ...]
    colour: Bgr
    opacity: float


class Words(NamedTuple):
    text: str
    font: str
    pixels: int
    anchor: Anchor
    x: float
    y: float
    colour: Bgr
    shadow: bool
    opacity: float


Mark = Solid | Polygon | Words
Painted = tuple[tuple[slice, slice], np.ndarray] | None
Lettering = tuple[str, str, int, Anchor]


class Glyphs(NamedTuple):
    mask: NDArray[np.uint8]
    left: int
    top: int


def font_file(name: str) -> Path:
    found = fonts.file_of(name)
    if found is None:
        raise UserError(f"{name!r} is not in the font set. Fix: pmag fonts")
    return found


def _pictures(frames: list[tuple[Mark, ...]], size: tuple[int, int]) -> Iterator[bytes]:
    painter = _Painter(size, _lettered(frames))
    yield from drawn_once_while_held(frames, painter.picture)


def layer(
    frames: list[tuple[Mark, ...]], size: tuple[int, int], fps: float, cache_to: Path
) -> Path:
    return cached_layer(
        "screen",
        [frames, size, fps, VERSION],
        _pictures(frames, size),
        size,
        fps,
        cache_to,
        "bgra",
    )


def _lettering(words: Words) -> Lettering:
    return words.text, words.font, words.pixels, words.anchor


def _lettered(frames: list[tuple[Mark, ...]]) -> "_Letters":
    wanted = {
        _lettering(mark)
        for marks in frames
        for mark in marks
        if isinstance(mark, Words)
    }
    capitals: set[Lettering] = {
        ("H", font, pixels, "bottom") for _, font, pixels, _ in wanted
    }
    groups: dict[tuple[str, int], list[Lettering]] = {}
    for each in sorted(wanted | capitals):
        groups.setdefault((each[1], each[2]), []).append(each)
    found: dict[Lettering, Glyphs] = {}
    for (font, pixels), group in groups.items():
        found |= _drawn(Path(font), pixels, group)
    cap_heights = {
        (font, pixels): len(found["H", font, pixels, "bottom"].mask)
        for _, font, pixels, _ in capitals
    }
    return _Letters(found, cap_heights)


class _Letters(NamedTuple):
    glyphs: dict[Lettering, Glyphs]
    cap_heights: dict[tuple[str, int], int]


def _anchor_across(anchor: Anchor, width: int, margin: int) -> tuple[int, str]:
    if anchor == "left":
        return margin, ""
    if anchor == "right":
        return width - margin, "-tw"
    return width // 2, "-tw/2"


def _drawn(
    font: Path, pixels: int, group: Sequence[Lettering]
) -> dict[Lettering, Glyphs]:
    longest = max(len(text) for text, *_ in group)
    width = math.ceil((longest * WIDEST_LETTER + 2) * pixels)
    height = math.ceil(CELL_HEIGHT * pixels)
    baseline = round(BASELINE_IN_CELL * pixels)
    if (width + 128) * (height + 128) > LARGEST_PADDED_PIXELS:
        raise UserError(
            f"text of {longest} characters, {pixels} pixels high, is too large to draw. "
            "Fix: a smaller size or fewer words"
        )
    at_once = max(1, min(MOST_TEXTS_AT_ONCE, SHEET_PIXELS // (width * height)))
    found = {}
    for batch in batched(group, at_once):
        sheet = _sheet(font, pixels, batch, (width, height), baseline)
        for number, each in enumerate(batch):
            cell = sheet[number * height : (number + 1) * height]
            across, _ = _anchor_across(each[3], width, pixels)
            found[each] = _cut_out(cell, across, baseline)
    return found


def _sheet(
    font: Path,
    pixels: int,
    batch: Sequence[Lettering],
    cell: tuple[int, int],
    baseline: int,
) -> NDArray[np.uint8]:
    width, height = cell
    size = (width, height * len(batch))
    drawn = [f"color=c=black:s={size[0]}x{size[1]}:r=1", "format=rgb24"]
    # Words go to ffmpeg in files, so that no character of them is read as a filter.
    with tempfile.TemporaryDirectory(prefix="pmag-words-") as made:
        for number, (text, _, _, anchor) in enumerate(batch):
            written = Path(made) / f"{number}.txt"
            written.write_text(text, encoding="utf-8")
            across, back = _anchor_across(anchor, width, pixels)
            drawn.append(
                f"drawtext=fontfile={quote(font)}:textfile={quote(written)}"
                f":expansion=none:fontsize={pixels}:fontcolor=white"
                f":x={across}{back}:y={number * height + baseline}-ascent"
            )
        raw = run_tool(
            "ffmpeg",
            *("-filter_complex", ",".join(drawn) + ",extractplanes=r[drawn]"),
            *("-map", "[drawn]", "-frames:v", "1", "-f", "rawvideo"),
        )
    return np.frombuffer(raw, np.uint8).reshape(size[1], size[0])


def _cut_out(cell: NDArray[np.uint8], across: int, baseline: int) -> Glyphs:
    rows, columns = np.nonzero(cell)
    if not len(rows):
        return Glyphs(np.zeros((0, 0), np.uint8), 0, 0)
    mask = cell[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
    return Glyphs(mask.copy(), int(columns.min()) - across, int(rows.min()) - baseline)


def _baseline_below(anchor: Anchor, cap_height: int) -> float:
    if anchor == "top":
        return cap_height
    if anchor == "bottom":
        return 0
    return cap_height / 2


def _paste(
    canvas: np.ndarray,
    mask: NDArray[np.uint8],
    left: int,
    top: int,
    colour: Bgr,
    opacity: float,
) -> None:
    height, width = canvas.shape[:2]
    rows, columns = mask.shape
    first_row, first_column = max(0, -top), max(0, -left)
    rows = max(first_row, min(rows, height - top))
    columns = max(first_column, min(columns, width - left))
    part = mask[first_row:rows, first_column:columns]
    if not part.size:
        return
    under = canvas[top + first_row : top + rows, left + first_column : left + columns]
    paint_over(under, np.ascontiguousarray(part), colour, opacity)


class _Painter:
    def __init__(self, size: tuple[int, int], letters: _Letters) -> None:
        self.size = size
        self.letters = letters
        self.solids_before: dict[tuple[Form, Pose], Painted] = {}
        self.solids: dict[tuple[Form, Pose], Painted] = {}

    def picture(self, marks: tuple[Mark, ...]) -> np.ndarray:
        width, height = self.size
        canvas = np.zeros((height, width, 4), np.uint8)
        self.solids_before, self.solids = self.solids, {}
        for mark in marks:
            if isinstance(mark, Solid):
                self.solid(canvas, mark)
            elif isinstance(mark, Polygon):
                self.polygon(canvas, mark)
            else:
                self.words(canvas, mark)
        return canvas

    def painted(self, form: Form, pose: Pose) -> Painted:
        key = form, pose
        if key not in self.solids:
            self.solids[key] = (
                self.solids_before[key]
                if key in self.solids_before
                else shape.painted(form, pose, self.size)
            )
        return self.solids[key]

    def solid(self, canvas: np.ndarray, mark: Solid) -> None:
        if painted := self.painted(mark.form, mark.pose):
            region, levels = painted
            paint_over(canvas[region], levels, mark.colour, 1)

    def polygon(self, canvas: np.ndarray, mark: Polygon) -> None:
        cover = np.zeros(canvas.shape[:2], np.uint8)
        corners = np.rint((np.array(mark.points) - 0.5) * (1 << SUBPIXEL_BITS)).astype(
            np.int32
        )
        cv2.fillConvexPoly(cover, corners, 255, cv2.LINE_AA, SUBPIXEL_BITS)
        paint_over(canvas, cover, mark.colour, mark.opacity)

    def words(self, canvas: np.ndarray, mark: Words) -> None:
        glyphs = self.letters.glyphs[_lettering(mark)]
        cap_height = self.letters.cap_heights[(mark.font, mark.pixels)]
        left = round(mark.x) + glyphs.left
        top = round(mark.y + _baseline_below(mark.anchor, cap_height)) + glyphs.top
        if mark.shadow:
            by = max(1, round(mark.pixels * SHADOW_OF_SIZE))
            _paste(canvas, glyphs.mask, left + by, top + by, (0, 0, 0), mark.opacity)
        _paste(canvas, glyphs.mask, left, top, mark.colour, mark.opacity)


def font_pixels(size: float, height: int) -> int:
    return max(LEAST_FONT_PIXELS, round(size * height))


def font_files(names: Iterable[str]) -> dict[str, str]:
    return {name: str(font_file(name)) for name in set(names)}
