import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    FINE_TIME_BASE,
    Canvas,
    effect,
    on_reel_time,
    only_on_frames,
    shown_frames,
)
from pocketmagpie.keys import FLOAT_NOISE
from pocketmagpie.state import UserError
from pocketmagpie.timing import HELD_FOR_THE_LAST, MADE_BETWEEN, PICTURES_OF_RUN_UP

PICTURES_MADE_PER_FRAME = 8
# On a river pan (0.7 s, 854x1280) half size took 11 s against 48 s, and its streaks were
# cleaner, because the block search reaches further.
MADE_SIZE_SHARE = 0.5
# minterpolate of ffmpeg 6.1 fails on a side under 32 pixels.
SMALLEST_SIDE_MADE = 32
# On the same pan, eight made pictures left a fine ripple in the streaks. This much blur
# hides it and keeps the clover of a slow shot.
RIPPLE_BLUR_OF_HEIGHT = 0.002
# Camera noise differs from frame to frame, so the difference is averaged with its
# neighbours and a floor taken off. At 1280 tall, noise of 4 levels showed through a floor
# of 3 and not of 4, and a pan at 15% of full contrast still got whole streaks.
NOISE_BLUR_OF_HEIGHT = 0.005
NOISE_FLOOR_LEVELS = 4
MOVEMENT_MASK_GAIN = 8
MOVEMENT_SPREAD_GAIN = 32
MOVEMENT_SPREAD_OF_HEIGHT = 0.02


class _Steps:
    def __init__(self, on: Canvas, rate: float, shown: range) -> None:
        self.fps = on.fps
        self.per_frame = rate / on.fps
        self.shown = shown

    def _step_of(self, frame: int) -> int:
        return math.floor(frame * self.per_frame + FLOAT_NOISE)

    def lengths(self) -> list[int]:
        steps = [self._step_of(frame) for frame in self.shown]
        return sorted({steps.count(step) for step in set(steps)})

    def frame(self) -> str:
        return f"floor(t*{self.fps}+0.5)"

    def _step(self, frame: str) -> str:
        return f"floor(({frame})*{self.per_frame:.17g}+{FLOAT_NOISE})"

    def _edge(self, step: str) -> str:
        return f"ceil(({step})/{self.per_frame:.17g}-{FLOAT_NOISE * 1000})"

    def outside(self) -> str:
        frame = self.frame()
        return f"lt({frame},{self.shown.start})+gte({frame},{self.shown.stop})"

    def starts(self) -> str:
        frame = self.frame()
        new = f"gt({self._step(frame)},{self._step(f'{frame}-1')})"
        return f"eq({frame},{self.shown.start})+{new}"

    def ends(self) -> str:
        frame = self.frame()
        last = f"gt({self._step(f'{frame}+1')},{self._step(frame)})"
        return f"eq({frame},{self.shown.stop - 1})+{last}"

    def first_of_step(self) -> str:
        step = self._step(self.frame())
        return f"max({self.shown.start},{self._edge(step)})"

    def length(self) -> str:
        step = self._step(self.frame())
        after = f"min({self.shown.stop},{self._edge(f'{step}+1')})"
        return f"({after}-{self.first_of_step()})"


def _with_capital_t(expression: str) -> str:
    return expression.replace("t*", "T*")


def _at_step_start(steps: _Steps) -> str:
    moved = (
        f"if({_with_capital_t(steps.outside())},{_with_capital_t(steps.frame())},"
        f"{_with_capital_t(steps.first_of_step())})"
    )
    return f"setpts='({moved}-0.01)/{steps.fps}/TB'"


def _held(steps: _Steps) -> str:
    return f"select='{steps.outside()}+{steps.starts()}',{_at_step_start(steps)}"


def _mean(steps: _Steps, length: int) -> str:
    return (
        f"tmix=frames={length},"
        f"select='{steps.outside()}+{steps.ends()}',"
        f"{_at_step_start(steps)}"
    )


def _side_made(side: int) -> int:
    return max(SMALLEST_SIDE_MADE, 2 * round(side * MADE_SIZE_SHARE / 2))


def _shot_range(on: Canvas) -> range:
    return range(on.shot_first_frame, on.shot_first_frame + on.shot_frames)


def _with_run_up(on: Canvas, shown: range) -> range:
    shot = _shot_range(on)
    first = max(shot.start, shown.start - PICTURES_OF_RUN_UP)
    return range(first, min(shot.stop, shown.stop + PICTURES_OF_RUN_UP))


def _last_of_each_frame(on: Canvas, steps: _Steps) -> str:
    before = steps.shown.start - on.shot_first_frame
    last = PICTURES_MADE_PER_FRAME - 1
    return (
        f"select='eq(mod(n,{PICTURES_MADE_PER_FRAME}),{last})',"
        f"{on_reel_time(on, _shot_range(on))},"
        f"trim=start_frame={before}:end_frame={before + len(steps.shown)}"
    )


def _made_between(on: Canvas, steps: _Steps, label: str) -> str:
    width, height = _side_made(on.width), _side_made(on.height)
    lengths = steps.lengths()
    made = "".join(f"[{label}_p{n}]" for n in range(len(lengths)))
    return (
        f"[{label}_made]scale={width}:{height},format=yuv444p,settb=1/{on.fps},setpts=N,"
        f"{HELD_FOR_THE_LAST},"
        f"{MADE_BETWEEN.format(fps=on.fps * PICTURES_MADE_PER_FRAME)},"
        f"split={len(lengths)}{made}"
    )


def _where_moving(on: Canvas) -> str:
    level = f"'clip((val-{NOISE_FLOOR_LEVELS})*{MOVEMENT_MASK_GAIN},0,255)'"
    return (
        f"blend=all_mode=difference,"
        f"gblur=sigma={NOISE_BLUR_OF_HEIGHT * on.height:.6f},"
        f"lutrgb=r={level}:g={level}:b={level},"
        f"format=gray,gblur=sigma={MOVEMENT_SPREAD_OF_HEIGHT * on.height:.6f},"
        f"lut=y='min(val*{MOVEMENT_SPREAD_GAIN},255)'"
    )


def _mean_with_the_next(on: Canvas, steps: _Steps) -> str:
    return (
        "tmix=frames=2,trim=start_frame=1,tpad=stop=1:stop_mode=clone,"
        f"{on_reel_time(on, _shot_range(on))},"
        f"select='{steps.ends()}',{_at_step_start(steps)}"
    )


def _plain_and_compared(
    on: Canvas, steps: _Steps, length: int, number: int, label: str
) -> list[str]:
    name = f"{label}_{number}"
    mean = f"[{label}_n{number}]"
    if length > 1:
        return [f"{mean}split[{name}_plain][{name}_compared]"]
    return [
        f"{mean}null[{name}_plain]",
        f"[{label}_next]{_mean_with_the_next(on, steps)}[{name}_compared]",
    ]


def _smooth_where_moving(
    on: Canvas, steps: _Steps, length: int, number: int, label: str
) -> list[str]:
    name = f"{label}_{number}"
    mean = (
        f"[{label}_p{number}]tmix=frames={length * PICTURES_MADE_PER_FRAME},"
        f"{_last_of_each_frame(on, steps)},"
        f"select='{steps.ends()}',{_at_step_start(steps)},"
        f"gblur=sigma={RIPPLE_BLUR_OF_HEIGHT * _side_made(on.height):.6f},"
        f"scale={on.width}:{on.height},format=gbrp[{name}_mean]"
    )
    overlaid = (
        f"[{name}_plain][{name}_streaks]overlay=format=gbrp:eof_action=repeat"
        f"[{name}_blurred]"
    )
    return [
        *_plain_and_compared(on, steps, length, number, label),
        f"[{label}_t{number}][{name}_compared]{_where_moving(on)}[{name}_moving]",
        mean,
        f"[{name}_mean][{name}_moving]alphamerge[{name}_streaks]",
        overlaid,
    ]


def _share_of_mean(on: Canvas, steps: _Steps, length: int, smear: float) -> str:
    inside = f"not({_with_capital_t(steps.outside())})"
    share = f"255*{smear:.6f}*{inside}*eq({_with_capital_t(steps.length())},{length})"
    return (
        f"color=c=black:s=2x2:r={on.fps},format=gray,"
        f"{on_reel_time(on, range(on.shot_first_frame, steps.shown.stop))},"
        f"select='{steps.outside()}+{steps.ends()}',{_at_step_start(steps)},"
        f"geq=lum='{share}',scale={on.width}:{on.height}:flags=neighbor"
    )


def _smeared(
    on: Canvas, steps: _Steps, smear: float, smooth: bool, label: str
) -> tuple[str, str]:
    lengths = steps.lengths()
    names = "".join(f"[{label}_m{n}]" for n in range(len(lengths)))
    if smooth and 1 in lengths:
        names += f"[{label}_next]"
    chains = [f"[{label}_means]{FINE_TIME_BASE},split={names.count('[')}{names}"]
    over = f"[{label}_held]"
    if smooth:
        held = "".join(f"[{label}_t{n}]" for n in range(len(lengths)))
        over = f"[{label}_under]"
        chains += [
            _made_between(on, steps, label),
            f"[{label}_held]split={1 + len(lengths)}{over}{held}",
        ]
    for number, length in enumerate(lengths):
        chains.append(f"[{label}_m{number}]{_mean(steps, length)}[{label}_n{number}]")
        mean = f"[{label}_n{number}]"
        if smooth:
            chains += _smooth_where_moving(on, steps, length, number, label)
            mean = f"[{label}_{number}_blurred]"
        chains += [
            f"{_share_of_mean(on, steps, length, smear)}[{label}_s{number}]",
            f"{mean}[{label}_s{number}]alphamerge=shortest=1[{label}_l{number}]",
            f"{over}[{label}_l{number}]overlay=format=gbrp:eof_action=repeat[{label}_o{number}]",
        ]
        over = f"[{label}_o{number}]"
    return ";".join(chains), over


def _stepped(on: Canvas, steps: _Steps, smear: float, smooth: bool, label: str) -> str:
    over = "overlay=format=gbrp:eof_action=repeat"
    used = ["keep", "from", "means", "made"][: 2 + bool(smear) + smooth]
    names = "".join(f"[{label}_{name}]" for name in used)
    start = f"split={len(used)}{names};[{label}_from]{FINE_TIME_BASE},{_held(steps)}"
    if not smear:
        return f"{start}[{label}_held];[{label}_keep][{label}_held]{over}"
    means, smeared = _smeared(on, steps, smear, smooth, label)
    return f"{start}[{label}_held];{means};[{label}_keep]{smeared}{over}"


@effect(
    examples=[
        {"rate": 8},
        {"rate": 6, "smear": 1},
        {"rate": 12, "smear": 0.5},
        {"rate": 12, "smear": 1, "smooth": True},
    ],
    by_reel_frame=True,
    reads_earlier_frames=True,
)
def step(
    on: Canvas,
    rate: Annotated[
        float,
        Field(
            ge=1,
            le=30,
            description="Pictures a second: each is held until the next step. Steps "
            "are counted on the reel's time.",
        ),
    ] = 8,
    smear: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="0 holds the step's first frame; 1 holds the mean of all the "
            "frames of the step, as a slow shutter.",
        ),
    ] = 0,
    smooth: Annotated[
        bool,
        Field(
            exclude_if=lambda smooth: not smooth,
            description="Make pictures between the frames before the mean, so that a "
            "fast thing leaves one streak and no separate copies. Needs smear above 0 "
            "and renders slowly.",
        ),
    ] = False,
) -> str:
    """Show fewer pictures a second: stop motion and step printing."""
    if smooth and not smear:
        raise UserError(
            "smooth with smear 0: a held frame has no mean to make smooth. "
            "Fix: set smear above 0, or leave smooth out"
        )
    shown = shown_frames(on)
    if not shown or rate >= on.fps:
        return "null"
    label = f"{on.instance}_step"
    steps = _Steps(on, rate, shown)
    if not smooth:
        return _stepped(on, steps, smear, smooth, label)
    # The streaks start with the effect, so overlay would hold every earlier full-size frame
    # of the shot: 7.1 GB against 0.4 GB for a 10 s shot at 1080x1920.
    near = _with_run_up(on, shown)
    alone = on._replace(shot_first_frame=near.start, shot_frames=len(near))
    chain = _stepped(alone, steps, smear, smooth, label)
    return only_on_frames(on, near, label, chain)
