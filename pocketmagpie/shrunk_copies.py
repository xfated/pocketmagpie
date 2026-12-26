import math
import re
import shutil
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from itertools import pairwise
from pathlib import Path
from threading import Lock
from typing import NamedTuple

# About five 4K pictures. On four processors, ffmpeg kept 0.4 GB for a 4K clip and 1.7 GB
# for one of 6240x4160, and it reads every clip of a scene at the same time. Copies of
# more scenes made a real final a fifth slower.
MOST_PIXELS_READ_AT_ONCE = 40_000_000
TIMES_LARGER_THAN_SHOWN = 2
# ffv1 wrote 0.4 to 1.3 bytes a pixel for real iPhone and camera clips, and 3 to 4 for pure noise.
BYTES_A_SAVED_PIXEL = 2
# Google's machine for hosted edits has a disk of 10 GB for everything.
BYTES_LEFT_FREE = 2 * 1024**3

_CHAIN_UP_TO_ITS_SIZE = re.compile(
    r"\[(?P<number>\d+):V:0\]"
    r"(?P<chain>[^\[]*?zscale=w=(?P<width>\d+):h=(?P<height>\d+):filter=lanczos)"
)
_ONE_PICTURE_REPEATED = re.compile(r"loop=loop=-1:size=1,setpts=N/\([^)]*\),")
_REEL_FPS = re.compile(r"fps=(?P<fps>[\d.]+):start_time=0")
_LAST_FRAME = re.compile(r"trim=end_frame=(?P<frames>\d+)")
# These turn a clip into full-range pictures, and ffmpeg 6.1 and 8.0 save those in different
# levels.
_CHANGES_ITS_LEVELS = re.compile(r":r=full|vidstabtransform")


class ClipRead(NamedTuple):
    size: tuple[int, int]
    frames_shown: int | None


class ShrunkCopy(NamedTuple):
    number: int
    size: tuple[int, int]
    made_with: str
    frames: int
    read_with: str

    @property
    def bytes_on_disk(self) -> int:
        return BYTES_A_SAVED_PIXEL * math.prod(self.size) * self.frames


class RoomOnDisk:
    def __init__(self) -> None:
        self._lock = Lock()
        self._promised = 0

    @contextmanager
    def promised(self, folder: Path, needed: int) -> Iterator[bool]:
        with self._lock:
            free = shutil.disk_usage(folder).free - self._promised
            fits = free - needed >= BYTES_LEFT_FREE
            if fits:
                self._promised += needed
        try:
            yield fits
        finally:
            if fits:
                with self._lock:
                    self._promised -= needed


def copies_worth_making(
    clips: Sequence[ClipRead], options: Sequence[str]
) -> list[ShrunkCopy]:
    chains = {
        int(chain["number"]): chain
        for chain in _CHAIN_UP_TO_ITS_SIZE.finditer(_filters(options))
    }
    pixels = {number: math.prod(clips[number].size) for number in chains}
    if len(chains) < 2 or sum(pixels.values()) <= MOST_PIXELS_READ_AT_ONCE:
        return []
    frames_of_the_scene = int(_value_of("-frames:v", options))
    copies = [
        _copy(chain, clips[number].frames_shown or frames_of_the_scene)
        for number, chain in chains.items()
        if _REEL_FPS.search(chain["chain"])
        and not _CHANGES_ITS_LEVELS.search(chain["chain"])
    ]
    worth_making = [
        copy
        for copy in copies
        if pixels[copy.number] > TIMES_LARGER_THAN_SHOWN * math.prod(copy.size)
    ]
    return sorted(worth_making, key=lambda copy: pixels[copy.number], reverse=True)


def options_reading(copies: Sequence[ShrunkCopy], options: Sequence[str]) -> list[str]:
    read_with = {copy.number: copy.read_with for copy in copies}

    def from_its_copy(chain: re.Match[str]) -> str:
        number = int(chain["number"])
        if number not in read_with:
            return chain.group()
        return f"[{number}:V:0]{read_with[number]}"

    filters = _filters(options)
    shrunk = _CHAIN_UP_TO_ITS_SIZE.sub(from_its_copy, filters)
    return [shrunk if option == filters else option for option in options]


def _copy(chain: re.Match[str], frames: int) -> ShrunkCopy:
    made_with = chain["chain"]
    fps = _REEL_FPS.findall(made_with)[-1]
    read_with = f"setpts=N/({fps}*TB),fps={fps}:start_time=0"
    ends = _LAST_FRAME.findall(made_with)
    if repeated := _ONE_PICTURE_REPEATED.search(made_with):
        made_with = made_with.replace(repeated.group(), "")
        read_with += f",{repeated.group().removesuffix(',')}"
    return ShrunkCopy(
        int(chain["number"]),
        (int(chain["width"]), int(chain["height"])),
        made_with,
        int(ends[-1]) if ends else frames,
        read_with,
    )


def _filters(options: Sequence[str]) -> str:
    return _value_of("-filter_complex", options)


def _value_of(name: str, options: Sequence[str]) -> str:
    return next((value for option, value in pairwise(options) if option == name), "")
