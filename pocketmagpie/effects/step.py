import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    FINE_TIME_BASE,
    Canvas,
    effect,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.keys import FLOAT_NOISE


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


def _share_of_mean(on: Canvas, steps: _Steps, length: int, smear: float) -> str:
    inside = f"not({_with_capital_t(steps.outside())})"
    share = f"255*{smear:.6f}*{inside}*eq({_with_capital_t(steps.length())},{length})"
    return (
        f"color=c=black:s=2x2:r={on.fps},format=gray,"
        f"{on_reel_time(on, range(on.shot_first_frame, steps.shown.stop))},"
        f"select='{steps.outside()}+{steps.ends()}',{_at_step_start(steps)},"
        f"geq=lum='{share}',scale={on.width}:{on.height}:flags=neighbor"
    )


def _smeared(on: Canvas, steps: _Steps, smear: float, label: str) -> tuple[str, str]:
    lengths = steps.lengths()
    names = "".join(f"[{label}_m{n}]" for n in range(len(lengths)))
    chains = [f"[{label}_means]{FINE_TIME_BASE},split={len(lengths)}{names}"]
    over = f"[{label}_held]"
    for number, length in enumerate(lengths):
        chains += [
            f"[{label}_m{number}]{_mean(steps, length)}[{label}_n{number}]",
            f"{_share_of_mean(on, steps, length, smear)}[{label}_s{number}]",
            f"[{label}_n{number}][{label}_s{number}]alphamerge=shortest=1[{label}_l{number}]",
            f"{over}[{label}_l{number}]overlay=format=gbrp:eof_action=repeat[{label}_o{number}]",
        ]
        over = f"[{label}_o{number}]"
    return ";".join(chains), over


@effect(
    examples=[
        {"rate": 8},
        {"rate": 6, "smear": 1},
        {"rate": 12, "smear": 0.5},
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
) -> str:
    """Show fewer pictures a second: stop motion and step printing."""
    shown = shown_frames(on)
    if not shown or rate >= on.fps:
        return "null"
    label = f"{on.instance}_step"
    steps = _Steps(on, rate, shown)
    over = "overlay=format=gbrp:eof_action=repeat"
    ways = 3 if smear else 2
    names = "".join(f"[{label}_{name}]" for name in ["keep", "from", "means"][:ways])
    start = f"split={ways}{names};[{label}_from]{FINE_TIME_BASE},{_held(steps)}"
    if not smear:
        return f"{start}[{label}_held];[{label}_keep][{label}_held]{over}"
    means, smeared = _smeared(on, steps, smear, label)
    return f"{start}[{label}_held];{means};[{label}_keep]{smeared}{over}"
