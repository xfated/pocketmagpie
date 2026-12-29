from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationInfo

from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    effect,
    enabled_around,
    inside_on_reel,
    just_before_each_frame,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.keys import UNIT, expression

Join = Literal["mix", "lighten", "darken"]
# 1 second held is 60 frames of 2160x3840 gbrp at 60 fps: measured 2.1 GB (mix) to 3.1 GB (lighten)
MOST_HELD_SECONDS = 1.0
FADED = {
    "lighten": "val*{share:.6f}",
    "darken": "maxval-(maxval-val)*{share:.6f}",
}


def _held_within_the_limit(gap: float, info: ValidationInfo) -> float:
    count = info.data.get("count", 1)
    if count * gap > MOST_HELD_SECONDS:
        raise ValueError(
            f"count times gap is {count * gap:g} seconds of held frames: at most "
            f"{MOST_HELD_SECONDS:g} second fits in memory"
        )
    return gap


def _delay(number: int, gap: float, fps: float) -> int:
    return max(1, round(number * gap * fps))


def _delayed_copy(label: str, first_shown: int, delay: int) -> str:
    repeated = f"loop=loop={delay}:size=1"
    if not first_shown:
        return repeated
    return (
        f"split=2[{label}_a][{label}_b];"
        f"[{label}_a]trim=end_frame={first_shown}[{label}_before];"
        f"[{label}_b]trim=start_frame={first_shown},setpts=PTS-STARTPTS,"
        f"{repeated}[{label}_after];"
        f"[{label}_before][{label}_after]concat=n=2:v=1:a=0"
    )


def _joined_copies(
    join: Join, label: str, copies: int, decay: float, enabled: str
) -> str:
    inputs = [f"[{label}_t{number}]" for number in range(copies + 1)]
    if join == "mix":
        weights = " ".join(f"{decay**number:.6f}" for number in range(copies + 1))
        return (
            f"{''.join(inputs)}mix=inputs={len(inputs)}:weights='{weights}'"
            f":duration=first:{enabled}"
        )
    chain = inputs[0]
    for number in range(1, copies + 1):
        chain += f"{inputs[number]}blend=all_mode={join}:shortest=1:{enabled}"
        if number < copies:
            chain += f"[{label}_j{number}];[{label}_j{number}]"
    return chain


def _faded(join: Join, share: float) -> str:
    if join == "mix":
        return ""
    level = FADED[join].format(share=share)
    return f",lutrgb=r='{level}':g='{level}':b='{level}'"


@effect(
    examples=[
        {"count": 3, "gap": 0.08, "strength": 1},
        {"count": 6, "gap": 0.05, "decay": 0.8, "join": "lighten"},
        {"count": 2, "gap": 0.15, "join": "darken"},
    ],
    over_its_span=True,
    reads_earlier_frames=True,
    run_up=lambda settings, fps: _delay(settings.count, settings.gap, fps),
)
def echo(
    on: Canvas,
    count: Annotated[int, Field(ge=1, le=8, description="Older copies shown.")] = 3,
    gap: Annotated[
        float,
        Field(
            ge=0.02,
            le=0.5,
            description="Seconds from one copy to the next older one. count times "
            "gap may be at most 1 second.",
        ),
        AfterValidator(_held_within_the_limit),
    ] = 0.08,
    decay: Annotated[
        float,
        Field(ge=0, le=1, description="Each older copy's share of the one before it."),
    ] = 0.6,
    strength: Annotated[
        KeyedFraction, Field(description="0 is the shot, 1 is the full trail.")
    ] = 1,
    join: Annotated[
        Join,
        Field(
            description="How the copies join: mix averages them; lighten lets bright "
            "things trail; darken lets dark things trail."
        ),
    ] = "mix",
) -> str:
    """Show fading copies of earlier frames of the shot over it: ghost trails, light trails."""
    shown = shown_frames(on)
    if not shown or strength == 0 or decay == 0:
        return "null"
    label = f"{on.instance}_echo"
    near_the_effect = enabled_around(shown, on.fps)
    in_step = on_reel_time(on, range(on.shot_first_frame, shown.stop))
    first_shown = shown.start - on.shot_first_frame
    names = "".join(f"[{label}_c{number}]" for number in range(count + 1))
    branches = [f"[{label}_c0]{in_step}[{label}_t0]"]
    for number in range(1, count + 1):
        delay = _delay(number, gap, on.fps)
        branches.append(
            f"[{label}_c{number}]{_delayed_copy(f'{label}{number}', first_shown, delay)},{in_step}"
            f"{_faded(join, decay**number)}[{label}_t{number}]"
        )
    trail = _joined_copies(join, label, count, decay, near_the_effect)
    inside = inside_on_reel(shown, on.fps)
    share = f"{inside}*({expression(strength, on.fps, UNIT, variable='T')})"
    return (
        f"split=2[{label}_keep][{label}_from];[{label}_from]split={count + 1}{names};"
        f"{';'.join(branches)};{trail}[{label}_trail];"
        f"color=c=black:s=2x2:r={on.fps},format=gray,{in_step},geq=lum='255*{share}'"
        f",scale={on.width}:{on.height}:flags=neighbor[{label}_share];"
        f"[{label}_trail][{label}_share]alphamerge=shortest=1"
        f",{just_before_each_frame(on)}[{label}_over];"
        f"[{label}_keep][{label}_over]overlay=format=gbrp:eof_action=pass"
    )
