import math
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    OPACITIES,
    Canvas,
    ColourKey,
    KeyedColour,
    KeyedFraction,
    colour_channels,
    colour_on_frames,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import (
    UNIT,
    Key,
    Keyed,
    first_value,
    on_frames,
    sendcmd_prefix,
    sendcmd_script,
)

BALANCE = Keyed(-1, 1)
CROSSOVER_REACH = 0.35
LUMA_WEIGHTS = (0.2126, 0.7152, 0.0722)
PLANES = "rgb"
Way = Literal["tint", "replace"]
Levels = list[int]


def luma_as_grey(when: str) -> str:
    red, green, blue = LUMA_WEIGHTS
    mixed = ":".join(f"{out}r={red}:{out}g={green}:{out}b={blue}" for out in PLANES)
    return f"colorchannelmixer={mixed}:{when}"


def _gamma(balance: float) -> float:
    crossover = 0.5 - CROSSOVER_REACH * balance
    return math.log(0.5) / math.log(crossover)


def _difference_from_grey(colour: Levels) -> list[float]:
    grey = sum(
        weight * level for weight, level in zip(LUMA_WEIGHTS, colour, strict=True)
    )
    return [level - grey for level in colour]


def _split_tone(shadows: Levels, highlights: Levels, gamma: float) -> list[str]:
    level = "(val/255)"
    toward = f"({level}^{gamma:.6f})"
    share = f"({toward}*{toward}*(3-2*{toward}))"
    return [
        f"128.5+4*{level}*(1-{level})*({low:.4f}+({high - low:.4f})*{share})"
        for low, high in zip(
            _difference_from_grey(shadows),
            _difference_from_grey(highlights),
            strict=True,
        )
    ]


def _duotone(shadows: Levels, highlights: Levels, gamma: float) -> list[str]:
    return [
        f"{low}.5+({high - low})*(val/255)^{gamma:.6f}"
        for low, high in zip(shadows, highlights, strict=True)
    ]


CURVES: dict[Way, Callable[[Levels, Levels, float], list[str]]] = {
    "tint": _split_tone,
    "replace": _duotone,
}


def _colour_on(
    colour: str | list[ColourKey], fps: float, frames: range
) -> Callable[[int], Levels]:
    if not isinstance(colour, list):
        return lambda _: colour_channels(colour)
    shown = colour_on_frames(colour, fps, frames)
    return lambda frame: colour_channels(shown[frame - frames.start])


def _lut(
    on: Canvas,
    way: Way,
    shadows: str | list[ColourKey],
    highlights: str | list[ColourKey],
    balance: float | list[Key],
) -> str:
    shown = shown_frames(on)
    low = _colour_on(shadows, on.fps, shown)
    high = _colour_on(highlights, on.fps, shown)
    lean = on_frames(balance, on.fps, BALANCE)

    def curves_on(frame: int) -> dict[str, str]:
        curves = CURVES[way](low(frame), high(frame), _gamma(lean(frame)))
        return dict(zip(PLANES, curves, strict=True))

    name = f"lutrgb@{on.instance}"
    options = ":".join(
        f"{plane}='{curve}'" for plane, curve in curves_on(shown.start).items()
    )
    made = f"{name}={options}:{enabled_on(shown, on.fps)}"
    if not any(isinstance(value, list) for value in (shadows, highlights, balance)):
        return made
    return f"sendcmd=c='{sendcmd_script(shown, on.fps, name, curves_on)}',{made}"


def rest_of(share: float | list[Key]) -> float | list[Key]:
    if isinstance(share, list):
        return [key.model_copy(update={"value": 1 - key.value}) for key in share]
    return 1 - share


def blend_sends_and_filter(
    on: Canvas, mode: str, strength: float | list[Key], options: str = ""
) -> tuple[str, str]:
    name = f"blend@{on.instance}"
    sent = sendcmd_prefix(strength, on.fps, shown_frames(on), name, OPACITIES, UNIT)
    mix = f"{name}=all_mode={mode}:all_opacity={first_value(strength):.6f}{options}"
    return sent, mix


@effect(
    examples=[
        {"way": "replace", "strength": 0.8},
        {"shadows": "#004c6d", "highlights": "#ff8c32", "strength": 1, "balance": 0.2},
    ]
)
def colour_map(
    on: Canvas,
    shadows: Annotated[
        KeyedColour, Field(description=f"Colour of the dark parts: {KEYED_COLOUR_HELP}")
    ] = "#0b2a3a",
    highlights: Annotated[
        KeyedColour,
        Field(description=f"Colour of the bright parts: {KEYED_COLOUR_HELP}"),
    ] = "#ffb070",
    strength: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is full.")
    ] = 0.5,
    balance: Annotated[
        float | list[Key],
        BALANCE,
        Field(
            description="Where the two colours cross over: above 0 gives more of the "
            "picture to the highlights' colour, below 0 to the shadows'."
        ),
    ] = 0,
    way: Annotated[
        Way,
        Field(
            description="tint: a split tone that keeps the shot's colours, brightness "
            "and black. replace: a duotone that runs from shadows to highlights."
        ),
    ] = "tint",
) -> str:
    """Give the dark and the bright parts their own colour."""
    shown = shown_frames(on)
    if not shown or strength == 0:
        return "null"
    name = on.instance
    when = enabled_on(shown, on.fps)
    drawn = f"{luma_as_grey(when)},{_lut(on, way, shadows, highlights, balance)}"
    mode, opacity = "grainmerge", strength
    if way == "replace":
        mode, opacity = "normal", rest_of(strength)
    sent, mix = blend_sends_and_filter(on, mode, opacity, f":{when}")
    split = f"split=2[{name}_shot][{name}_grey];[{name}_grey]{drawn},{sent}null"
    return f"{split}[{name}_map];[{name}_shot][{name}_map]{mix}"
