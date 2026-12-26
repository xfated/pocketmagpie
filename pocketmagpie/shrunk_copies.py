import re
from collections.abc import Sequence
from itertools import pairwise
from typing import NamedTuple

# About five 4K pictures. On four processors, ffmpeg kept 0.4 GB for a 4K clip and 1.7 GB
# for one of 6240x4160, and it reads every clip of a scene at the same time. Copies of
# more scenes made a real final a fifth slower.
MOST_PIXELS_READ_AT_ONCE = 40_000_000
TIMES_LARGER_THAN_SHOWN = 2

_CHAIN_UP_TO_ITS_SIZE = re.compile(
    r"\[(?P<source>\d+):V:0\]"
    r"(?P<chain>[^\[]*?zscale=w=(?P<width>\d+):h=(?P<height>\d+):filter=lanczos)"
)
_ONE_PICTURE_REPEATED = re.compile(r"loop=loop=-1:size=1,setpts=N/\([^)]*\),")
_REEL_FPS = re.compile(r"fps=(?P<fps>[\d.]+):start_time=0")
_LAST_FRAME = re.compile(r"trim=end_frame=(?P<frames>\d+)")


class ShrunkCopy(NamedTuple):
    source: int
    size: tuple[int, int]
    made_with: str
    frames: int
    read_with: str


def copies_worth_making(
    sizes: Sequence[tuple[int, int]], options: Sequence[str]
) -> list[ShrunkCopy]:
    chains = list(_CHAIN_UP_TO_ITS_SIZE.finditer(_filters(options)))
    read = {int(chain["source"]) for chain in chains}
    pixels = [width * height for width, height in sizes]
    if len(read) < 2 or sum(pixels[each] for each in read) <= MOST_PIXELS_READ_AT_ONCE:
        return []
    frames = int(_value_of("-frames:v", options))
    copies = [
        _copy(chain, frames) for chain in chains if _REEL_FPS.search(chain["chain"])
    ]
    return [
        copy
        for copy in copies
        if pixels[copy.source] > TIMES_LARGER_THAN_SHOWN * copy.size[0] * copy.size[1]
    ]


def reading(copies: Sequence[ShrunkCopy], options: Sequence[str]) -> list[str]:
    read_with = {copy.source: copy.read_with for copy in copies}

    def from_its_copy(chain: re.Match[str]) -> str:
        source = int(chain["source"])
        if source not in read_with:
            return chain.group()
        return f"[{source}:V:0]{read_with[source]}"

    filters = _filters(options)
    shrunk = _CHAIN_UP_TO_ITS_SIZE.sub(from_its_copy, filters)
    return [shrunk if option == filters else option for option in options]


def _copy(chain: re.Match[str], frames: int) -> ShrunkCopy:
    made_with = chain["chain"]
    fps = _REEL_FPS.findall(made_with)[-1]
    read_with = f"settb=1/{fps},setpts=N"
    ends = _LAST_FRAME.findall(made_with)
    if repeated := _ONE_PICTURE_REPEATED.search(made_with):
        made_with = made_with.replace(repeated.group(), "")
        read_with += f",{repeated.group().removesuffix(',')}"
    return ShrunkCopy(
        int(chain["source"]),
        (int(chain["width"]), int(chain["height"])),
        made_with,
        int(ends[-1]) if ends else frames,
        read_with,
    )


def _filters(options: Sequence[str]) -> str:
    return _value_of("-filter_complex", options)


def _value_of(name: str, options: Sequence[str]) -> str:
    return next((value for option, value in pairwise(options) if option == name), "")
