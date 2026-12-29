import math
from typing import NamedTuple

from pocketmagpie.effects.base import (
    LARGEST_SIGMA,
    shown_at,
    timed_as_in_the_whole_shot,
)
from pocketmagpie.insets import POSITION, ROTATION, ROUNDING_NOISE, SOFT, InsetBox
from pocketmagpie.keys import expression, moved_in_a_frame, on_frames, sendcmd_script
from pocketmagpie.shadows import BLUR_REACH_IN_SIGMAS

# The same as in layers/text.html, so that titles and insets blur alike.
LEAST_BLURRED_MOVEMENT = 0.5
LEAST_DEVIATION = 0.1
SPARE_PIXELS = 1
EVEN_SIZE_LOSES_PIXELS = 2

Deviations = tuple[float, float]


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

    soft = on_frames(box.soft, fps, SOFT)
    out_of_focus = [soft(frame) * frame_size[1] for frame in frames]

    def moving(number: int) -> Deviations:
        wide, high = (
            moved_in_a_frame(way, number) * box.motion_blur for way in (across, down)
        )
        if math.hypot(wide, high) < LEAST_BLURRED_MOVEMENT:
            return 0, 0
        return abs(wide) / math.sqrt(12), abs(high) / math.sqrt(12)

    return [
        (math.hypot(wide, spread), math.hypot(high, spread))
        for (wide, high), spread in zip(
            map(moving, range(len(frames))), out_of_focus, strict=True
        )
    ]


class Canvas(NamedTuple):
    box: InsetBox
    smear: list[Deviations]
    first: int
    fps: float
    frame_size: tuple[int, int]

    @property
    def turns(self) -> bool:
        return self.box.rotation != 0

    @property
    def needed(self) -> bool:
        return self.turns or any(map(any, self.smear))

    def reach(self, frame: int) -> tuple[float, float]:
        across, down = self._reach_unturned(frame)
        if self.turns:
            across = down = math.hypot(across, down)
        return across, down

    def _reach_unturned(self, frame: int) -> tuple[float, float]:
        smear = self.smear[min(frame - self.first, len(self.smear) - 1)]
        across, down = (
            max(abs(centre), abs(1 - centre)) * edge
            + BLUR_REACH_IN_SIGMAS * spread
            + EVEN_SIZE_LOSES_PIXELS
            for centre, edge, spread in zip(
                self._centre(frame), self.frame_size, smear, strict=True
            )
        )
        return across, down

    def _centre(self, frame: int) -> list[float]:
        return [
            on_frames(keys, self.fps, POSITION)(frame)
            for keys in (self.box.x, self.box.y)
        ]

    @property
    def _cut_to_the_frame(self) -> bool:
        return self.turns and self.box.enlarged_when_shown() > 1

    def _held(self, picture: tuple[int, int]) -> tuple[float, float]:
        if not self.turns:
            return picture
        diagonal = math.hypot(*picture)
        if not self._cut_to_the_frame:
            return diagonal, diagonal
        frames = range(self.first, self.first + len(self.smear))
        across, down = zip(*map(self._reach_unturned, frames), strict=True)
        return min(diagonal, 2 * max(across)), min(diagonal, 2 * max(down))

    @property
    def room(self) -> tuple[int, int]:
        across, down = (
            math.ceil(BLUR_REACH_IN_SIGMAS * max(way))
            for way in zip(*self.smear, strict=True)
        )
        return across, down

    def size(self, picture: tuple[int, int]) -> tuple[int, int]:
        held = self._held(picture)
        wide, high = (
            math.ceil((edge + 2 * (reach + SPARE_PIXELS)) / 2) * 2
            for edge, reach in zip(held, self.room, strict=True)
        )
        return wide, high

    def filters(
        self, picture: tuple[int, int], shown: range, name: str, frames_before: int
    ) -> str:
        wide, high = self.size(picture)
        if self._cut_to_the_frame:
            wide, high = (edge + 2 * SPARE_PIXELS for edge in picture)
        return (
            f",format=gbrap,pad=w={wide}:h={high}:x='(ow-iw)/2':y='(oh-ih)/2':"
            f"color=black@0:eval=frame{self._carried_on_past_the_frame(picture)},premultiply=inplace=1"
            f"{self._turned(shown, picture, frames_before)}{self.blurred(shown, name)},unpremultiply=inplace=1"
        )

    def _carried_on_past_the_frame(self, picture: tuple[int, int]) -> str:
        if not self.box.soft or self.turns or isinstance(self.box.scale, list):
            return ""
        wide, high = self.size(picture)
        across, down = (wide - picture[0]) // 2, (high - picture[1]) // 2
        frames = range(self.first, self.first + len(self.smear))
        sides = []
        for keys, edge, names, pixels in (
            (self.box.x, self.box.width, ("left", "right"), across),
            (self.box.y, self.box.height, ("top", "bottom"), down),
        ):
            centre = on_frames(keys, self.fps, POSITION)
            centres = [centre(frame) for frame in frames]
            half = edge * self.box.scale / 2 + ROUNDING_NOISE
            cut_off = max(centres) <= half, min(centres) >= 1 - half
            sides += [
                f"{name}={pixels * cut}"
                for name, cut in zip(names, cut_off, strict=True)
            ]
        return f",fillborders={':'.join(sides)}:mode=smear"

    def _turned(
        self, shown: range, picture: tuple[int, int], frames_before: int
    ) -> str:
        if not self.turns:
            return ""
        time = f"(t+{(shown.start - frames_before) / self.fps:.6f})"
        degrees = expression(self.box.rotation, self.fps, ROTATION, variable=time)
        size = ""
        if self._cut_to_the_frame:
            wide, high = self.size(picture)
            size = f":ow={wide}:oh={high}"
        rotate = f"rotate=a='({degrees})*PI/180'{size}:c=black@0"
        return f",{timed_as_in_the_whole_shot(rotate, frames_before, self.fps)}"

    def blurred(self, shown: range, name: str) -> str:
        smear = self.smear[shown.start - self.first : shown.stop - self.first]
        moving = [number for number, way in enumerate(smear) if any(way)]
        if not moving:
            return ""

        def sigmas(number: int) -> dict[str, float]:
            return {
                option: min(LARGEST_SIGMA, max(LEAST_DEVIATION, deviation))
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
