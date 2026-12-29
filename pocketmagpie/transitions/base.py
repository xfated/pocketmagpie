import math
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

import numpy as np
from numpy.typing import NDArray
from pydantic import AfterValidator, BeforeValidator, Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import GRAY_TO_RGB, looped_still
from pocketmagpie.keys import (
    UNIT,
    Ease,
    Key,
    NamedOrCurve,
    eased,
    eased_value,
    expression,
    refuse_settle,
)
from pocketmagpie.pointed import PointedObject
from pocketmagpie.state import Folder, Seconds, State
from pocketmagpie.timing import Playback
from pocketmagpie.toolkit import Registry

CUT = "cut"
SOFT_JOINS = ("mix", "dip")
MOVES_LITTLE = 0.01
type Align = Literal["centre", "before", "after"]


class Pace(NamedTuple):
    ease: Ease = "linear"
    way: Literal["open", "close"] = "open"
    from_: float = 0
    to: float = 1


type CutOutOnFrame = Callable[[int], NDArray[np.bool_] | None]
type Side = Literal["a", "b"]
type ObjectMatte = Callable[[Side, PointedObject], Path]
type GreyFirstFrame = Callable[[Side], Path]


class Source(NamedTuple):
    folder: Folder
    clip: str
    clip_in: Seconds
    freeze: bool
    starts: Seconds
    frames: int
    skipped: int
    flash: int | None = None
    cut_outs: Callable[[int], CutOutOnFrame] | None = None
    playback: Playback = Playback(1)
    footage: Seconds = 0


class Finished(NamedTuple):
    video: Path
    frames: int


class Window(NamedTuple):
    width: int
    height: int
    fps: float
    frames: int
    cache: Path
    pace: Pace = Pace()
    source: Source | None = None
    label: str = "matte"
    shots_up_to_here: tuple[Finished, ...] = ()
    objects: ObjectMatte | None = None
    grey_first_frame: GreyFirstFrame | None = None


class Then(State):
    transition: str = CUT
    length: Seconds | None = Field(default=None, gt=0)
    align: Align = "centre"
    settings: dict[str, Any] = Field(default_factory=dict)


TRANSITIONS = Registry("transition")
find = TRANSITIONS.find


def transition[F: Callable[..., str]](
    *,
    examples: list[dict[str, Any]],
    version: int = 1,
    needs_overlap: bool = True,
    length: Seconds | None = None,
    shots_needed: int = 1,
    reads_earlier_shots: bool = False,
    draws_text: bool = False,
) -> Callable[[F], F]:
    def add(make: F) -> F:
        return TRANSITIONS.register(
            examples=examples,
            version=version,
            needs_overlap=needs_overlap,
            length=length,
            shots_needed=shots_needed,
            reads_earlier_shots=reads_earlier_shots,
            draws_text=draws_text,
        )(make)

    return add


def default_length(name: str) -> Seconds | None:
    length: Seconds | None = find(name).extra["length"]
    return length


def needs_overlap(name: str) -> bool:
    return bool(find(name).extra["needs_overlap"])


def reads_earlier_shots(name: str) -> bool:
    return bool(find(name).extra["reads_earlier_shots"])


def draws_text(name: str) -> bool:
    return bool(find(name).extra["draws_text"])


def shots_needed(name: str) -> int:
    return int(find(name).extra["shots_needed"])


def off_the_frame(angle: float) -> tuple[float, float]:
    across, down = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    longest = max(abs(across), abs(down))
    return across / longest, down / longest


STANDS_STILL_WITHIN_PIXELS = 1e-6


# Every pixel round the frame costs as much as one inside it, so there are none along a side
# that a move leaves alone.
def room_to_move(on: Window, reach: tuple[float, float]) -> tuple[int, int]:
    across, down = (abs(each) > STANDS_STILL_WITHIN_PIXELS for each in reach)
    return on.width * across, on.height * down


def padded_by(spare: tuple[int, int], colour: str) -> str:
    across, down = spare
    return f"pad=w=iw+{2 * across}:h=ih+{2 * down}:x={across}:y={down}:color={colour}"


# A curve ends just short of 1, and overlay and crop cut down to whole pixels.
CURVE_STEPS = 10000


def still_input(on: Window, path: Path, pixels: str) -> str:
    return (
        f"{colours.picture_filter(path)},format={pixels},{looped_still(on.fps)},"
        f"trim=end_frame={on.frames}"
    )


def frame_by_time(fps: float) -> str:
    # overlay counts n from 1 on the window's first frame and crop from 0, so both
    # use the time.
    return f"round(t*{fps:.6f})"


def eased_to_the_end(ease: Ease, progress: str) -> str:
    shaped = eased(ease, progress)
    if isinstance(ease, list):
        return f"min(1,max(0,round({shaped}*{CURVE_STEPS})/{CURVE_STEPS}))"
    return shaped


# ffmpeg 6.1's overlay=alpha=premultiplied darkens planar RGB by 16 levels, so what is under
# is dimmed by the coverage and the light is added on top.
def laid_over_premultiplied(light: str, under: str) -> str:
    return (
        f"[{light}]split[{light}_light][{light}_coverage];"
        f"[{light}_coverage]lutrgb=r=0:g=0:b=0[{light}_shadow];"
        f"[{under}][{light}_shadow]overlay=alpha=straight:format=gbrp:shortest=1"
        f"[{light}_dimmed];[{light}_light]format=gbrp[{light}_lit];"
        f"[{light}_dimmed][{light}_lit]blend=all_mode=addition:shortest=1"
    )


def in_whole_frames(fps: float) -> str:
    # The renderer's fps filter drops the last frame of a graph that ends on a finer clock.
    return f"settb=1/{fps:.6f},setpts=N"


def smoothstep(progress: str) -> str:
    return f"(st(0,{progress});ld(0)*ld(0)*(3-2*ld(0)))"


def cut_frame(frames: int) -> int:
    return frames // 2


def _middle(ease: Ease) -> float:
    return eased_value(ease, 0.5)


def _part_way_at_the_cut(ease: Ease | None) -> Ease | None:
    if ease is not None and not 0 < _middle(ease) < 1:
        raise ValueError(
            "a curve must be part way through its move at the middle of the window, "
            "where the cut is. Fix: a curve that rises before its middle and ends "
            "after it"
        )
    return ease


CutEase = Annotated[
    NamedOrCurve | None,
    BeforeValidator(refuse_settle),
    AfterValidator(_part_way_at_the_cut),
]


def clamped_ease(ease: Ease, progress: float) -> float:
    return min(1, max(0, eased_value(ease, progress)))


def _eased_travel(ease: Ease, frame: str, on: Window, *, arriving: bool) -> str | None:
    here, last = cut_frame(on.frames), on.frames - 1
    shaped = eased(ease, f"min(({frame}+{here * arriving})/{last},1)")
    if arriving:
        shaped, beside_cut = f"(1-{shaped})", 1 - clamped_ease(ease, here / last)
    else:
        beside_cut = clamped_ease(ease, (here - 1) / last)
    if beside_cut < MOVES_LITTLE:
        return None
    return f"min(1,max(0,{shaped}*{1 / beside_cut:.6f}))"


def travelled(ease: CutEase, frame: str, on: Window, *, arriving: bool) -> str:
    if ease is not None and (
        moved := _eased_travel(ease, frame, on, arriving=arriving)
    ):
        return moved
    here = cut_frame(on.frames)
    frames = on.frames - here if arriving else here
    along = f"min({frame}/{max(frames - 1, 1)},1)"
    return f"pow({'(1-' + along + ')' if arriving else along},2)"


def eased_weights(on: Window, ease: Ease, first: int, last: int, frames: int) -> str:
    one_pixel = f"color=c=black:s=1x1:r={on.fps:.6f},format=gray"
    keys = [Key(at=first, value=0), Key(at=last, value=1, ease=ease)]
    weight = expression(keys, on.fps, UNIT, variable="N", exact=True)
    return (
        f"{one_pixel},trim=end_frame={frames},geq=lum='255*{weight}+0.5',"
        f"scale={on.width}:{on.height}:flags=neighbor,{GRAY_TO_RGB}"
    )


def check(name: str, settings: dict[str, Any]) -> dict[str, Any]:
    return find(name).settings.model_validate(settings).model_dump(mode="json")


def graph(then: Then, on: Window) -> str:
    found = find(then.transition)
    return str(found.make(on, **dict(found.settings.model_validate(then.settings))))
