import math
from typing import NamedTuple

from pocketmagpie.effects.base import shown_at
from pocketmagpie.insets import POSITION, ROTATION, InsetBox
from pocketmagpie.keys import expression, on_frames, sendcmd_script
from pocketmagpie.shadows import BLUR_REACH_IN_SIGMAS

# The same as in layers/text.html, so that titles and insets blur alike.
LEAST_BLURRED_MOVEMENT = 0.5
# gblur takes 0 to 1024, and a sigma of 0 is never sent to it.
LEAST_DEVIATION = 0.1
MOST_DEVIATION = 1024
SPARE_PIXELS = 1

Deviations = tuple[float, float]


def moved_in_a_frame(positions: list[float], number: int) -> float:
    def step(to: int) -> float | None:
        if 0 < to < len(positions):
            return positions[to] - positions[to - 1]
        return None

    before, after = step(number), step(number + 1)
    if before is None or after is None:
        return before or after or 0
    if before * after <= 0:
        return 0
    return min(before, after, key=abs)


def deviations(
    box: InsetBox, frames: range, fps: float, frame_size: tuple[int, int]
) -> list[Deviations]:
    across, down = (
        [edge * at(frame) for frame in frames]
        for edge, at in zip(
            frame_size,
            (on_frames(keys, fps, POSITION) for keys in (box.x, box.y)),
            strict=True,
        )
    )

    def on(number: int) -> Deviations:
        wide, high = (
            moved_in_a_frame(way, number) * box.motion_blur for way in (across, down)
        )
        if math.hypot(wide, high) < LEAST_BLURRED_MOVEMENT:
            return 0, 0
        return abs(wide) / math.sqrt(12), abs(high) / math.sqrt(12)

    return [on(number) for number in range(len(frames))]


def turns(box: InsetBox) -> bool:
    return box.rotation != 0


class Canvas(NamedTuple):
    box: InsetBox
    smear: list[Deviations]
    first: int
    fps: float

    @property
    def needed(self) -> bool:
        return turns(self.box) or any(map(any, self.smear))

    def size(self, picture: tuple[int, int]) -> tuple[int, int]:
        room = [math.ceil(BLUR_REACH_IN_SIGMAS * max(way)) for way in zip(*self.smear)]
        held = [math.hypot(*picture)] * 2 if turns(self.box) else picture
        wide, high = (
            math.ceil((edge + 2 * (reach + SPARE_PIXELS)) / 2) * 2
            for edge, reach in zip(held, room, strict=True)
        )
        return wide, high

    def filters(self, picture: tuple[int, int], shown: range, name: str) -> str:
        wide, high = self.size(picture)
        return (
            f",format=gbrap,pad=w={wide}:h={high}:x='(ow-iw)/2':y='(oh-ih)/2':"
            "color=black@0:eval=frame,premultiply=inplace=1"
            f"{self._turned(shown)}{self._blurred(shown, name)},unpremultiply=inplace=1"
        )

    def _turned(self, shown: range) -> str:
        if not turns(self.box):
            return ""
        time = f"(t+{shown.start / self.fps:.6f})"
        degrees = expression(self.box.rotation, self.fps, ROTATION, variable=time)
        return f",rotate=a='({degrees})*PI/180':c=black@0"

    def _blurred(self, shown: range, name: str) -> str:
        smear = self.smear[shown.start - self.first : shown.stop - self.first]
        moving = [number for number, way in enumerate(smear) if any(way)]
        if not moving:
            return ""

        def sigmas(number: int) -> dict[str, float]:
            return {
                option: min(MOST_DEVIATION, max(LEAST_DEVIATION, deviation))
                for option, deviation in zip(
                    ("sigma", "sigmaV"), smear[number], strict=True
                )
            }

        target = f"gblur@{name}"
        script = sendcmd_script(range(len(smear)), self.fps, target, sigmas)
        first = ":".join(f"{option}={value:.6f}" for option, value in sigmas(0).items())
        enabled = "+".join(shown_at(run, self.fps) for run in _runs(moving))
        return f",sendcmd=c='{script}',{target}={first}:steps=2:enable='{enabled}'"


def _runs(frames: list[int]) -> list[range]:
    runs: list[range] = []
    for frame in frames:
        if runs and runs[-1].stop == frame:
            runs[-1] = range(runs[-1].start, frame + 1)
        else:
            runs.append(range(frame, frame + 1))
    return runs
