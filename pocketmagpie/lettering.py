import unicodedata
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from pathlib import Path
from statistics import mean, median
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.colour import quote
from pocketmagpie.ink import CHANGED_A_LOT_LEVELS
from pocketmagpie.state import State, UserError
from pocketmagpie.tools import run_tool

SCRIPTS = ("LATIN", "GREEK", "CYRILLIC")
LEAST_DIFFERENT_LETTERS = 3
NAMED_FONTS = 3
# The shares of a height and the margin were chosen on a real reel with inverting captions.
MARK_HEIGHT_SHARE = 0.5
LEAST_HEIGHT_SHARE = 0.5
MARGIN_SHARE = 0.1
DRAWN_PIXELS = 160
DRAWN_CELL = DRAWN_PIXELS * 2
DRAWN_ACROSS = 8
FONTS_AT_ONCE = 8

Mask = NDArray[np.bool_]
Box = tuple[slice, slice]
Word = list[tuple[str, Mask]]


class Likeness(State):
    name: str
    alike: float


class Part(NamedTuple):
    left: int
    top: int
    mask: Mask

    @property
    def right(self) -> int:
        return self.left + int(self.mask.shape[1])

    @property
    def bottom(self) -> int:
        return self.top + int(self.mask.shape[0])


def comparable_letters(text: str) -> str | None:
    letters = "".join(c for c in text if c.isalnum())
    known = all(
        c.isdigit() or unicodedata.name(c, "").startswith(SCRIPTS) for c in letters
    )
    return letters if letters and known else None


def letters_between(
    behind: NDArray[np.uint8], shown: NDArray[np.uint8], box: Box, letters: str
) -> Word | None:
    changed = cv2.absdiff(behind[box], shown[box]).max(axis=-1)
    return _word(changed > CHANGED_A_LOT_LEVELS, letters)


def letters_by_colour(
    picture: NDArray[np.uint8], box: Box, letters: str
) -> Word | None:
    rows, columns = box
    margin = max(2, round(MARGIN_SHARE * (rows.stop - rows.start)))
    top, left = max(0, rows.start - margin), max(0, columns.start - margin)
    around = picture[top : rows.stop + margin, left : columns.stop + margin]
    ring = np.ones(around.shape[:2], bool)
    ring[margin // 2 : -(margin // 2), margin // 2 : -(margin // 2)] = False
    far = np.linalg.norm(around - np.median(around[ring], axis=0), axis=-1)
    _, split = cv2.threshold(
        far.clip(0, 255).astype(np.uint8), 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU
    )
    inside = split[rows.start - top :, columns.start - left :]
    return _word(
        inside[: rows.stop - rows.start, : columns.stop - columns.start] > 0, letters
    )


def _word(mask: Mask, letters: str) -> Word | None:
    closed = cv2.morphologyEx(
        np.pad(mask, 1).astype(np.uint8),
        cv2.MORPH_CLOSE,
        np.ones((3, 3), np.uint8),
    )
    parts = _with_marks_joined(_parts(closed[1:-1, 1:-1] > 0))
    heights = sorted((part.mask.shape[0] for part in parts), reverse=True)
    if len(heights) < len(letters):
        return None
    usual_letter_height = median(heights[: len(letters)])
    least = LEAST_HEIGHT_SHARE * usual_letter_height
    tall = sorted(
        (part for part in parts if part.mask.shape[0] >= least),
        key=lambda part: part.left,
    )
    if len(tall) != len(letters):
        return None
    return [(letter, part.mask) for letter, part in zip(letters, tall, strict=True)]


def _parts(mask: Mask) -> list[Part]:
    _, labels, stats, _ = cv2.connectedComponentsWithStats(
        mask.astype(np.uint8), connectivity=8
    )
    return [
        Part(
            int(left),
            int(top),
            labels[top : top + height, left : left + width] == label,
        )
        for label, (left, top, width, height, _) in enumerate(stats)
        if label
    ]


def _with_marks_joined(parts: list[Part]) -> list[Part]:
    joined = sorted(parts, key=lambda part: -part.mask.shape[0])
    for place in reversed(range(len(joined))):
        mark = joined[place]
        under = next(
            (
                other
                for other, part in enumerate(joined)
                if other != place and _sits_on(mark, part)
            ),
            None,
        )
        if under is not None:
            joined[under] = _union(mark, joined[under])
            del joined[place]
    return joined


def _sits_on(mark: Part, letter: Part) -> bool:
    height = letter.mask.shape[0]
    return (
        mark.mask.shape[0] < MARK_HEIGHT_SHARE * height
        and mark.bottom <= letter.top
        and letter.top - mark.bottom < MARK_HEIGHT_SHARE * height
        and min(mark.right, letter.right) > max(mark.left, letter.left)
    )


def _union(one: Part, other: Part) -> Part:
    left, top = min(one.left, other.left), min(one.top, other.top)
    size = (
        max(one.bottom, other.bottom) - top,
        max(one.right, other.right) - left,
    )
    mask = np.zeros(size, bool)
    for part in (one, other):
        mask[
            part.top - top : part.bottom - top, part.left - left : part.right - left
        ] |= part.mask
    return Part(left, top, mask)


def drawn_letters(font: Path, letters: Sequence[str]) -> dict[str, Mask]:
    rows = list(batched(letters, DRAWN_ACROSS))
    width, height = DRAWN_ACROSS * DRAWN_CELL, len(rows) * DRAWN_CELL
    drawn = [f"color=c=black:s={width}x{height}:r=1", "format=gray"]
    for row, line in enumerate(rows):
        for column, letter in enumerate(line):
            drawn.append(
                f"drawtext=fontfile={quote(font)}:text={letter}:expansion=none"
                f":fontsize={DRAWN_PIXELS}:fontcolor=white"
                f":x={column * DRAWN_CELL + DRAWN_PIXELS // 2}"
                f":y={row * DRAWN_CELL + DRAWN_PIXELS // 2}"
            )
    raw = run_tool(
        "ffmpeg",
        *("-filter_complex", ",".join(drawn) + "[drawn]", "-map", "[drawn]"),
        *("-frames:v", "1", "-f", "rawvideo"),
    )
    sheet = np.frombuffer(raw, np.uint8).reshape(height, width) > 127
    found = {}
    for number, letter in enumerate(letters):
        row, column = divmod(number, DRAWN_ACROSS)
        cell = sheet[
            row * DRAWN_CELL : (row + 1) * DRAWN_CELL,
            column * DRAWN_CELL : (column + 1) * DRAWN_CELL,
        ]
        ys, xs = np.nonzero(cell)
        if len(ys):
            found[letter] = cell[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    return found


def alike(seen: Mask, drawn: Mask) -> float:
    height, width = seen.shape
    scaled_width = max(1, round(drawn.shape[1] * height / drawn.shape[0]))
    scaled = cv2.resize(
        drawn.astype(np.uint8) * 255,
        (scaled_width, height),
        interpolation=cv2.INTER_AREA,
    )
    across = max(width, scaled_width)
    one, other = np.zeros((2, height, across), bool)
    one[:, (across - width) // 2 :][:, :width] = seen
    other[:, (across - scaled_width) // 2 :][:, :scaled_width] = scaled > 127
    return float((one & other).sum() / max((one | other).sum(), 1))


def closest_fonts(
    texts: Sequence[Sequence[Word]], fonts: dict[str, Path]
) -> list[list[Likeness]]:
    compared = [[word for word in words if _enough(word)] for words in texts]
    letters = sorted(
        {letter for words in compared for word in words for letter, _ in word}
    )
    if not letters:
        return [[] for _ in texts]
    with ThreadPoolExecutor(FONTS_AT_ONCE) as pool:
        drawn = pool.map(lambda path: _drawn_if_it_can(path, letters), fonts.values())
        made = dict(zip(fonts, drawn, strict=True))
    return [
        max(
            (_closest(word, made) for word in words),
            key=lambda found: found[0].alike if found else 0,
            default=[],
        )
        for words in compared
    ]


def _drawn_if_it_can(font: Path, letters: Sequence[str]) -> dict[str, Mask]:
    try:
        return drawn_letters(font, letters)
    except UserError:
        return {}


def _enough(word: Word) -> bool:
    return len({letter for letter, _ in word}) >= LEAST_DIFFERENT_LETTERS


def _closest(word: Word, fonts: dict[str, dict[str, Mask]]) -> list[Likeness]:
    scored = [
        (mean(alike(mask, drawn[letter]) for letter, mask in word), name)
        for name, drawn in fonts.items()
        if all(letter in drawn for letter, _ in word)
    ]
    best = sorted(scored, key=lambda each: (-each[0], each[1]))[:NAMED_FONTS]
    return [Likeness(name=name, alike=round(score, 3)) for score, name in best]
