from collections.abc import Callable
from typing import NamedTuple

from pocketmagpie.colour import LUMA
from pocketmagpie.effects.base import (
    LUMA_AS_GREY,
    Canvas,
    ColourKey,
    Moving,
    channel_expressions,
    channels_on_frames,
    colour_channels,
    covered_frames,
    enabled_on,
)
from pocketmagpie.keys import UNIT, on_frames, sendcmd_script

HIGHEST_THRESHOLD = 0.999
CHANNELS = "rgb"
Values = Callable[[int], dict[str, float]]


class Plane(NamedTuple):
    width: int
    height: int


def working_plane(on: Canvas, most_rows: int) -> Plane:
    rows = min(on.height, most_rows)
    return Plane(max(1, round(rows * on.width / on.height)), rows)


def commanded(
    on: Canvas,
    shown: range,
    kind: str,
    part: str,
    values_on: Values,
    moves: bool,
    commands: list[str],
) -> str:
    name = f"{kind}@{on.instance}_{part}"
    if moves:
        commands.append(sendcmd_script(shown, on.fps, name, values_on))
    first = ":".join(f"{k}={v:.6f}" for k, v in values_on(shown.start).items())
    return f"{name}={first}"


def sent(commands: list[str]) -> str:
    return f"sendcmd=c='{';'.join(commands)}'," if commands else ""


def _knee(threshold: Moving, fps: float) -> Values:
    threshold_on = on_frames(threshold, fps, UNIT)

    def values(frame: int) -> dict[str, float]:
        low = min(threshold_on(frame), HIGHEST_THRESHOLD)
        return {f"{plane}imin": low for plane in CHANNELS}

    return values


def _tinted(
    on: Canvas,
    shown: range,
    colour: str | list[ColourKey],
    tint: Moving,
    strength: Moving,
    gain: float,
) -> Values:
    levels = channels_on_frames(colour, on.fps, shown)
    tint_on = on_frames(tint, on.fps, UNIT)
    strength_on = on_frames(strength, on.fps, UNIT)

    def values(frame: int) -> dict[str, float]:
        share, level = tint_on(frame), [v / 255 for v in levels(frame)]
        amount = strength_on(frame) * gain
        return {
            f"{out}{source}": amount
            * ((1 - share) * (out == source) + share * level[number] * weight)
            for number, out in enumerate(CHANNELS)
            for source, weight in zip(CHANNELS, LUMA, strict=True)
        }

    return values


def highlights(
    on: Canvas,
    shown: range,
    plane: Plane,
    *,
    threshold: Moving,
    colour: str | list[ColourKey],
    tint: Moving,
    strength: Moving,
    commands: list[str],
    gain: float = 1,
) -> str:
    moving_tint = any(isinstance(value, list) for value in (colour, tint, strength))
    knee = commanded(
        on,
        shown,
        "colorlevels",
        "knee",
        _knee(threshold, on.fps),
        isinstance(threshold, list),
        commands,
    )
    tinted = commanded(
        on,
        shown,
        "colorchannelmixer",
        "tint",
        _tinted(on, shown, colour, tint, strength, gain),
        moving_tint,
        commands,
    )
    name = f"{on.instance}_light"
    return (
        f"scale={plane.width}:{plane.height}:flags=area,format=gbrp16le"
        f",split[{name}_own][{name}_grey];"
        f"[{name}_grey]{LUMA_AS_GREY},{knee}[{name}_level];"
        f"[{name}_own][{name}_level]blend=all_mode=multiply,{tinted}"
    )


def screened_over_shot(
    on: Canvas, light: str, commands: list[str], finish: str = ""
) -> str:
    name = f"{on.instance}_shot"
    enabled = enabled_on(covered_frames(on), on.fps)
    return (
        f"split[{name}_keep][{name}_in];"
        f"[{name}_in]{sent(commands)}{light},format=gbrp"
        f",scale={on.width}:{on.height}:flags=bilinear{finish}[{name}_light];"
        f"[{name}_keep][{name}_light]blend=all_mode=screen:{enabled}"
    )


def channel_shares(colour: str | list[ColourKey], fps: float) -> list[str]:
    if isinstance(colour, list):
        return [f"({level})/255" for level in channel_expressions(colour, fps)]
    return [f"{level / 255:.6f}" for level in colour_channels(colour)]
