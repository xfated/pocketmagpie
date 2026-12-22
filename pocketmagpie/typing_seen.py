from collections.abc import Iterable, Iterator
from statistics import median
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.cutouts import clip_file, frame_range, pictures_of, rounded
from pocketmagpie.presets import fit
from pocketmagpie.proxies import proxy_fps, proxy_size, ready_proxy
from pocketmagpie.scan import moving_video
from pocketmagpie.state import Folder, Seconds, State, clamp_range

Grey = NDArray[np.uint8]

# Chosen on proxies of a made-up 1960x2080 terminal recording and of drawn ones: its
# text stays readable at this size, and encoder noise stays under this many grey levels.
LONG_EDGE = 1280
CHANGED_LEVELS = 30
GAP_JOINED_PART = 1 / 80
SMALLEST_GLYPH_PIXELS = 8
TALLEST_GLYPH_PART = 0.1
WIDEST_GLYPH_HEIGHTS = 1.5

SMALLEST_STEP_HEIGHTS = 0.1
LONGEST_STEP_HEIGHTS = 3
TYPICAL_STEP_HEIGHTS = 1.2
# The encoder leaves changed specks one pixel high beside fresh text.
SHORTEST_KEY_HEIGHTS = 0.3
TALLEST_KEY_HEIGHTS = 1.6
WIDEST_KEY_HEIGHTS = 5
WIDEST_WRAPPED_WORD_HEIGHTS = 8
WRAP_DROP_HEIGHTS = (0.7, 2.2)
WRAP_INDENT_HEIGHTS = 1.5
CARET_HEIGHTS = 0.6

SAME_WIDTH = 0.8
BURST_ENDS = 1.5
SENT_WITHIN = 3
FEWEST_KEYS = 5
CLEARED_SHARE = 0.5
PLACE_DIGITS = 4


class Box(NamedTuple):
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def middle(self) -> float:
        return (self.top + self.bottom) / 2

    def joined(self, other: "Box") -> "Box":
        return Box(
            min(self.left, other.left),
            min(self.top, other.top),
            max(self.right, other.right),
            max(self.bottom, other.bottom),
        )


class KeyPress(NamedTuple):
    frame: int
    x: float
    y: float


class Found(NamedTuple):
    keys: list[KeyPress]
    sent: int | None
    box: Box


def changed_boxes(before: Grey, after: Grey) -> list[Box]:
    changed = (cv2.absdiff(before, after) > CHANGED_LEVELS).astype(np.uint8)
    gap = max(1, round(max(before.shape) * GAP_JOINED_PART)) | 1
    padded = cv2.copyMakeBorder(changed, 0, 0, gap, gap, cv2.BORDER_CONSTANT)
    closed = cv2.morphologyEx(padded, cv2.MORPH_CLOSE, np.ones((1, gap), np.uint8))
    _, _, found, _ = cv2.connectedComponentsWithStats(closed[:, gap:-gap])
    return [
        Box(int(left), int(top), int(left + wide), int(top + high))
        for left, top, wide, high, _ in found[1:]
    ]


def _character_sized(box: Box, picture_height: int) -> bool:
    return (
        SMALLEST_GLYPH_PIXELS <= box.height <= picture_height * TALLEST_GLYPH_PART
        and box.width <= box.height * WIDEST_GLYPH_HEIGHTS
    )


class Line:
    def __init__(self, frame: int, box: Box) -> None:
        self.opened = frame
        self.opening = box
        self.row = box
        self.caret = box.right
        self.whole = box
        self.touched = frame
        self.keys: list[tuple[int, Box]] = []
        self.steps: list[int] = []
        self.sent: int | None = None
        self.typed: Grey | None = None

    @property
    def height(self) -> int:
        return self.row.height

    def on_row(self, box: Box) -> bool:
        reach = max(self.height, box.height) / 2
        return (
            abs(box.middle - self.row.middle) <= reach
            and self._tall_as_a_key(box)
            and box.width <= self.height * WIDEST_KEY_HEIGHTS
            and abs(box.right - self.caret) <= self.height * LONGEST_STEP_HEIGHTS
        )

    def _tall_as_a_key(self, box: Box) -> bool:
        return SHORTEST_KEY_HEIGHTS <= box.height / self.height <= TALLEST_KEY_HEIGHTS

    def is_step(self, box: Box) -> bool:
        step = box.right - self.caret
        least = self.height * SMALLEST_STEP_HEIGHTS
        return step > least or (bool(self.keys) and step < -least)

    def wraps_to(self, box: Box) -> bool:
        drop = (box.middle - self.row.middle) / self.height
        return (
            len(self.keys) >= 2
            and WRAP_DROP_HEIGHTS[0] < drop <= WRAP_DROP_HEIGHTS[1]
            and abs(box.left - self.row.left) <= self.height * WRAP_INDENT_HEIGHTS
            and self._tall_as_a_key(box)
            and box.width <= self.height * WIDEST_WRAPPED_WORD_HEIGHTS
        )

    def press(self, frame: int, box: Box, *, wrapped: bool) -> None:
        if wrapped:
            self.row = box
        else:
            self.steps.append(abs(box.right - self.caret))
            self.row = self.row.joined(box)
        self.caret = box.right
        self.whole = self.whole.joined(box)
        self.keys.append((frame, box))
        self.touched = frame

    def take(self, frame: int, boxes: list[Box]) -> list[Box]:
        beside = [box for box in boxes if self.on_row(box)]
        stepping = [box for box in beside if self.is_step(box)]
        if stepping:
            farthest = max(stepping, key=lambda box: abs(box.right - self.caret))
            self.press(frame, farthest, wrapped=False)
            return beside
        if wrapped := next((box for box in boxes if self.wraps_to(box)), None):
            self.press(frame, wrapped, wrapped=True)
            return [*beside, wrapped]
        if beside:
            self.touched = frame
        return beside

    def open_at(self, frame: int, rate: float) -> bool:
        last = self.keys[-1][0] if self.keys else self.touched
        return self.sent is None and frame - last <= BURST_ENDS * rate

    def _typed_part(self, picture: Grey) -> Grey:
        right = self.caret - round(self.height * CARET_HEIGHTS)
        return picture[self.row.top : self.row.bottom, self.row.left : max(0, right)]

    def remember(self, picture: Grey) -> None:
        self.typed = self._typed_part(picture).copy()

    def watch_for_sending(self, frame: int, picture: Grey, rate: float) -> None:
        if self.sent is not None or not self.keys or self.typed is None:
            return
        if frame - self.keys[-1][0] > SENT_WITHIN * rate:
            return
        if _mostly_changed(self.typed, self._typed_part(picture)):
            self.sent = frame

    def found(self) -> Found | None:
        if len(self.keys) < FEWEST_KEYS - 1:
            return None
        keys = self._with_opening_key()
        if len(keys) < FEWEST_KEYS:
            return None
        if median(self.steps) > self.height * TYPICAL_STEP_HEIGHTS:
            return None
        return Found(
            [KeyPress(frame, box.right, box.middle) for frame, box in keys],
            self.sent,
            self.whole,
        )

    def _with_opening_key(self) -> list[tuple[int, Box]]:
        usual = median(box.width for _, box in self.keys)
        if self.opening.width < usual * SAME_WIDTH:
            return self.keys
        first_box = self.keys[0][1]
        opening = self.opening._replace(top=first_box.top, bottom=first_box.bottom)
        return [(self.opened, opening), *self.keys]


def _mostly_changed(before: Grey, after: Grey) -> bool:
    if not before.size:
        return False
    ink = cv2.absdiff(before, np.full_like(before, np.median(before))) > CHANGED_LEVELS
    changed = cv2.absdiff(before, after) > CHANGED_LEVELS
    return bool(ink.any() and changed[ink].mean() > CLEARED_SHARE)


def find_bursts(pictures: Iterable[Grey], rate: float) -> list[Found]:
    lines: list[Line] = []
    before: Grey | None = None
    for frame, picture in enumerate(pictures):
        if before is not None:
            for line in lines:
                line.watch_for_sending(frame, picture, rate)
            _follow(lines, frame, picture, changed_boxes(before, picture), rate)
        before = picture
    found = [burst for line in lines if (burst := line.found())]
    return sorted(found, key=lambda burst: burst.keys[0].frame)


def _follow(
    lines: list[Line], frame: int, picture: Grey, boxes: list[Box], rate: float
) -> None:
    lines[:] = [
        line
        for line in lines
        if line.open_at(frame, rate) or len(line.keys) >= FEWEST_KEYS - 1
    ]
    open_lines = [line for line in lines if line.open_at(frame, rate)]
    for line in sorted(open_lines, key=lambda line: -len(line.keys)):
        keys = len(line.keys)
        taken = line.take(frame, boxes)
        boxes = [box for box in boxes if box not in taken]
        if len(line.keys) > keys:
            line.remember(picture)
    lines += [
        Line(frame, box) for box in boxes if _character_sized(box, picture.shape[0])
    ]


class Place(State):
    x: float
    y: float
    width: float
    height: float


class Press(State):
    at: Seconds
    x: float
    y: float


class Burst(State):
    from_: Seconds = Field(alias="from")
    to: Seconds
    sent: Seconds | None
    box: Place
    keys: list[Press]


class Typing(State):
    clip: str
    start: Seconds
    end: Seconds
    typing: list[Burst]


def _in_parts(found: Found, size: tuple[int, int], first: int, rate: float) -> Burst:
    width, height = size

    def at(frame: int) -> Seconds:
        return rounded((first + frame) / rate)

    def part(pixels: float, side: int) -> float:
        return round(pixels / side, PLACE_DIGITS)

    keys = [
        Press(at=at(key.frame), x=part(key.x, width), y=part(key.y, height))
        for key in found.keys
    ]
    box = found.box
    return Burst.model_validate(
        {
            "from": keys[0].at,
            "to": keys[-1].at,
            "sent": None if found.sent is None else at(found.sent),
            "box": Place(
                x=part(box.left, width),
                y=part(box.top, height),
                width=part(box.width, width),
                height=part(box.height, height),
            ),
            "keys": keys,
        }
    )


def typed_in(folder: Folder, clip: str, start: Seconds, end: Seconds | None) -> Typing:
    file = clip_file(folder, clip)
    video = moving_video(file)
    start, end = clamp_range(start, end, video.duration, "no typing", clip)
    proxy, rate = ready_proxy(folder, file), proxy_fps(folder, file)
    first, total = frame_range(start, end, rate)
    wide, high = proxy_size(folder, file)
    size = fit(wide, high, LONG_EDGE)
    pictures: Iterator[Grey] = (
        picture[..., 0]
        for picture in pictures_of(proxy, size, first, total, rate, "gray")
    )
    bursts = find_bursts(pictures, rate)
    return Typing(
        clip=clip,
        start=rounded(start),
        end=rounded(end),
        typing=[_in_parts(found, size, first, rate) for found in bursts],
    )
