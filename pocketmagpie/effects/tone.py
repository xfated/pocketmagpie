import math
from collections.abc import Callable
from typing import Annotated

from pydantic import Field

from pocketmagpie.colour import DISPLAY_GAMMA, LUMA, SAME_LEVELS_IN_RGB
from pocketmagpie.effects.base import (
    LAYER_MIX,
    Canvas,
    KeyedFraction,
    Moving,
    covered_frames,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.keys import UNIT, WIDTH, Key, Keyed, on_frames, sendcmd_script

SATURATION = Keyed(-1, 1)
EXPOSURE = Keyed(-3, 3)
CONTRAST = Keyed(-1, 1)
MIDDLE_GREY = 128
LEVELS = 255
PLANES = "rgb"
# colorchannelmixer refuses a gain outside -2 to 2.
LARGEST_GAIN = 2

Options = dict[str, float | str]


# swscale turns 8 bits into floats or 16 bits up to 1 level low, and writes floats that
# are no whole level up to 1.6 levels off (ffmpeg 6.1 and 8.0); zscale is exact.
def _converted(pixels: str) -> str:
    return f"{SAME_LEVELS_IN_RGB},format={pixels}"


@effect(
    version=2,
    examples=[
        {"saturation": -1, "contrast": 0.2},
        {
            "saturation": [
                {"at": 0.34, "value": -1},
                {"at": 0.5, "value": -0.2, "ease": "hold"},
            ],
            "contrast": 0.2,
        },
        {
            "exposure": [
                {"at": 0.34, "value": 0},
                {"at": 0.6, "value": 3, "ease": "cubic-in"},
            ],
            "saturation": -0.5,
            "contrast": 0.2,
        },
        {
            "contrast": 0.3,
            "saturation": -0.5,
            "x": 0.25,
            "y": 0.5,
            "width": 0.5,
            "height": 1,
        },
    ],
)
def tone(
    on: Canvas,
    saturation: Annotated[
        float | list[Key],
        SATURATION,
        Field(
            description="-1 is black and white, 0 as shot, 1 twice as colourful, as in `pmag edit grade`."
        ),
    ] = 0,
    exposure: Annotated[
        float | list[Key],
        EXPOSURE,
        Field(
            description="Stops of light: 1 doubles it, -1 halves it. Unlike `pmag edit grade`, bright parts blow out to white."
        ),
    ] = 0,
    contrast: Annotated[
        float | list[Key],
        CONTRAST,
        Field(description="-1 is flat middle grey, 0 as shot, 1 twice the contrast."),
    ] = 0,
    x: Annotated[
        KeyedFraction,
        Field(description="Centre of the part changed, from the left edge."),
    ] = 0.5,
    y: Annotated[
        KeyedFraction,
        Field(description="Centre of the part changed, from the top edge."),
    ] = 0.5,
    width: Annotated[
        float | list[Key],
        WIDTH,
        Field(description="Width of the part changed, as a part of the frame's width."),
    ] = 1,
    height: Annotated[
        float | list[Key],
        WIDTH,
        Field(
            description="Height of the part changed, as a part of the frame's height."
        ),
    ] = 1,
) -> str:
    """Change the colour, brightness and contrast of the frame, or a box of it: black and white, a snap to colour, a bloom to white."""
    if not shown_frames(on):
        return "format=gbrp"
    stages = []
    if exposure != 0:
        stages += [_converted("gbrp16le"), _exposed(on, exposure)]
    if saturation != 0 or contrast != 0:
        stages += [_converted("gbrapf32le"), *_mixed(on, saturation, contrast)]
    if not stages:
        return "format=gbrp"
    changed = ",".join([*stages, _converted("gbrp")])
    if (x, y, width, height) == (0.5, 0.5, 1, 1):
        return f"format=gbrp,{changed}"
    return _boxed(on, changed, (x, width), (y, height))


def _commanded(
    on: Canvas,
    filter_name: str,
    options_on: Callable[[int], Options],
    moves: bool,
    fixed: str = "",
    suffix: str = "",
) -> str:
    shown = shown_frames(on)
    target = f"{filter_name}@{on.instance}{suffix}"
    options = ":".join(
        f"{option}={value:.6f}" if isinstance(value, float) else f"{option}={value}"
        for option, value in options_on(shown.start).items()
    )
    made = f"{target}={options}{fixed}"
    if not moves:
        return made
    return f"sendcmd=c='{sendcmd_script(shown, on.fps, target, options_on)}',{made}"


def _exposed(on: Canvas, exposure: Moving) -> str:
    stops_on = on_frames(exposure, on.fps, EXPOSURE)

    def levels_on(frame: int) -> Options:
        gain = 2 ** (stops_on(frame) / DISPLAY_GAMMA)
        white_in, white_out = min(1.0, 1 / gain), min(1.0, gain)
        return {
            **{f"{plane}imax": white_in for plane in PLANES},
            **{f"{plane}omax": white_out for plane in PLANES},
        }

    enabled = f":{enabled_on(covered_frames(on), on.fps)}"
    # lutrgb clips 16-bit RGB at 65280, below white (ffmpeg 6.1 and 8.0); colorlevels doesn't.
    return _commanded(on, "colorlevels", levels_on, isinstance(exposure, list), enabled)


def _gains(saturation: float, contrast: float) -> Options:
    colourful, steep = 1 + saturation, 1 + contrast
    gains: Options = {}
    for out in PLANES:
        for source, share in zip(PLANES, LUMA.tolist(), strict=True):
            own = colourful if out == source else 0
            gains[f"{out}{source}"] = steep * ((1 - colourful) * share + own)
        gains[f"{out}a"] = MIDDLE_GREY * (1 - steep) / LEVELS
    return gains


def _fits(gains: Options) -> bool:
    return all(abs(float(gain)) <= LARGEST_GAIN for gain in gains.values())


def _mixed(on: Canvas, saturation: Moving, contrast: Moving) -> list[str]:
    saturation_on = on_frames(saturation, on.fps, SATURATION)
    contrast_on = on_frames(contrast, on.fps, CONTRAST)

    def both(frame: int) -> Options:
        return _gains(saturation_on(frame), contrast_on(frame))

    enabled = f":{enabled_on(covered_frames(on), on.fps)}"
    saturation_moves = isinstance(saturation, list)
    contrast_moves = isinstance(contrast, list)
    if all(_fits(both(frame)) for frame in shown_frames(on)):
        moves = saturation_moves or contrast_moves
        return [_commanded(on, "colorchannelmixer", both, moves, enabled)]
    return [
        _commanded(
            on,
            "colorchannelmixer",
            lambda frame: _gains(saturation_on(frame), 0),
            saturation_moves,
            enabled,
        ),
        _commanded(
            on,
            "colorchannelmixer",
            lambda frame: _gains(0, contrast_on(frame)),
            contrast_moves,
            enabled,
            suffix="_contrast",
        ),
    ]


def _as_written_in_flat(value: Moving) -> Moving:
    # `COVER` in flat.py gets each number with 6 decimals, and both must take the same
    # pixels.
    if isinstance(value, list):
        return [key.model_copy(update={"value": round(key.value, 6)}) for key in value]
    return round(value, 6)


def _covered_pixels(centre: float, length: float, size: int) -> tuple[int, int]:
    low, high = (centre - length / 2) * size, (centre + length / 2) * size
    first = max(0, math.ceil(low - 0.5))
    return first, min(size, math.floor(high - 0.5) + 1) - first


def _boxed(
    on: Canvas,
    changed: str,
    across: tuple[Moving, Moving],
    down: tuple[Moving, Moving],
) -> str:
    x_on, width_on = (
        on_frames(_as_written_in_flat(value), on.fps, bounds)
        for value, bounds in zip(across, (UNIT, WIDTH), strict=True)
    )
    y_on, height_on = (
        on_frames(_as_written_in_flat(value), on.fps, bounds)
        for value, bounds in zip(down, (UNIT, WIDTH), strict=True)
    )

    def box_on(frame: int) -> Options:
        left, wide = _covered_pixels(x_on(frame), width_on(frame), on.width)
        top, tall = _covered_pixels(y_on(frame), height_on(frame), on.height)
        # drawbox takes a width or height of 0 as the whole frame's.
        if wide <= 0 or tall <= 0:
            left, top, wide, tall = on.width, on.height, 1, 1
        return {"x": str(left), "y": str(top), "w": str(wide), "h": str(tall)}

    moves = any(isinstance(value, list) for value in (*across, *down))
    # drawbox paints "white" on gray as 235; inverting a black plane gives 255.
    drawn = _commanded(on, "drawbox", box_on, moves, ":color=invert:t=fill")
    name = f"{on.instance}_tone"
    return ";".join(
        [
            f"format=gbrp,split=3[{name}_shot][{name}_copy][{name}_blank]",
            f"[{name}_copy]{changed}[{name}_changed]",
            f"[{name}_blank]lutrgb=g=0,extractplanes=g,{drawn}[{name}_box]",
            f"[{name}_changed][{name}_box]alphamerge[{name}_layer]",
            (
                f"[{name}_shot][{name}_layer]{LAYER_MIX}"
                f":{enabled_on(covered_frames(on), on.fps)}"
            ),
        ]
    )
