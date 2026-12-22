from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from numpy.typing import NDArray

Matte = NDArray[np.bool_]
Packed = NDArray[np.uint8]
Gray = NDArray[np.uint8]
Flow = NDArray[np.float32]

# Out of 255, and pixels. Chosen on five real 1 s pieces of footage and four with a moving
# subject, with made-up faults, 640 px.
PICTURE_MATCH = 10
MATCH_PATCH = 9
# OpenCV's DIS flow refuses or crashes on smaller pictures.
SMALLEST_FLOW_EDGE = 32


def unpack(packed: Packed, shape: tuple[int, int]) -> Matte:
    size = shape[0] * shape[1]
    return np.unpackbits(packed, count=size).reshape(shape).astype(bool)


@dataclass
class _Frame:
    picture: Gray
    to_previous: Flow | None = None
    to_next: Flow | None = None


class _Window:
    def __init__(self, pictures: Iterable[Gray]) -> None:
        self._unread = iter(pictures)
        self._dis = cv2.DISOpticalFlow.create(cv2.DISOPTICAL_FLOW_PRESET_FAST)
        self._frames: deque[_Frame] = deque()
        self._first = 0

    def slide(self, first: int, last: int) -> None:
        while self._first + len(self._frames) <= last:
            self._read()
        while self._first < first:
            self._frames.popleft()
            self._first += 1

    def picture(self, number: int) -> Gray:
        return self._frames[number - self._first].picture

    def flow(self, from_: int, neighbour: int) -> Flow:
        frame = self._frames[from_ - self._first]
        found = frame.to_next if neighbour > from_ else frame.to_previous
        assert found is not None
        return found

    def _read(self) -> None:
        frame = _Frame(next(self._unread))
        if self._frames:
            last = self._frames[-1]
            last.to_next = self._calculated(last.picture, frame.picture)
            frame.to_previous = self._calculated(frame.picture, last.picture)
        self._frames.append(frame)

    def _calculated(self, from_: Gray, to: Gray) -> Flow:
        return np.asarray(self._dis.calc(from_, to, None), np.float32)  # type: ignore[call-overload]


def _sampled(
    image: NDArray[Any], at: Flow, border: int = cv2.BORDER_CONSTANT
) -> NDArray[Any]:
    return cv2.remap(image, at, None, cv2.INTER_LINEAR, borderMode=border)


def _voted(
    window: _Window,
    kept: Sequence[Packed | None],
    number: int,
    voters: range,
    shape: tuple[int, int],
) -> Packed:
    own = kept[number]
    assert own is not None
    height, width = shape
    grid = np.dstack(np.meshgrid(np.arange(width), np.arange(height))).astype(
        np.float32
    )
    mine = unpack(own, shape)
    yes = mine.astype(np.float32)
    total = np.ones(shape, np.float32)
    later = range(number + 1, voters.stop)
    earlier = range(number - 1, voters.start - 1, -1)
    for neighbours in (later, earlier):
        at, previous = grid.copy(), number
        for neighbour in neighbours:
            flow = window.flow(previous, neighbour)
            at += _sampled(flow, at, cv2.BORDER_REPLICATE)
            previous = neighbour
            vote = kept[neighbour]
            if vote is None:
                continue
            seen = _sampled(window.picture(neighbour), at)
            apart = cv2.absdiff(seen, window.picture(number))
            matches = cv2.blur(apart, (MATCH_PATCH, MATCH_PATCH)) < PICTURE_MATCH
            matches &= ((at >= 0) & (at < (width, height))).all(axis=2)
            yes += _sampled(unpack(vote, shape).astype(np.float32), at) * matches
            total += matches
    won = (yes * 2 > total) | ((yes * 2 == total) & mine)
    return np.packbits(won) if won.any() else own


def steadied(
    pictures: Iterable[Gray],
    kept: Sequence[Packed | None],
    shape: tuple[int, int],
    reach: int,
) -> list[Packed | None]:
    too_small = min(shape) < SMALLEST_FLOW_EDGE
    if reach < 1 or too_small or all(each is None for each in kept):
        return list(kept)
    window = _Window(pictures)
    made: list[Packed | None] = []
    for number, own in enumerate(kept):
        first = max(0, min(number - reach, len(kept) - 1 - 2 * reach))
        voters = range(first, min(len(kept), first + 2 * reach + 1))
        window.slide(voters.start, voters.stop - 1)
        made.append(
            None if own is None else _voted(window, kept, number, voters, shape)
        )
    return made
