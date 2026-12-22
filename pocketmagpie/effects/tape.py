import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    Canvas,
    KeyedFraction,
    Moving,
    effect,
    enabled_around,
    enabled_on,
    inside_on_reel,
    just_before_each_frame,
    on_reel_time,
    shown_frames,
)
from pocketmagpie.keys import (
    FIRST_FREE_REGISTER,
    UNIT,
    expression,
    on_frames,
    sendcmd_script,
)

SCAN_LINES = 240
STREAKS_ACROSS_THE_HEIGHT = 48
BLEED_SOFTNESS = 0.01
BLEED_LAG = 0.009
WOBBLE_MOST = 0.015
TEAR_MOST = 0.035
# displace moves a pixel 127 at most, so a 3840-row final can't shift further than this.
LARGEST_SHIFT = 127 / 3840
BAND_HEIGHT = 0.16
BAND_HEIGHTS_A_SECOND = 0.3
STREAK_GRAIN_LEVELS = 24
DROPOUT_LEVELS = 90
DROPOUT_SHARE = 0.008
BAND_STREAK_SHARE = 0.3
BAND_HAZE_LEVELS = 60
DARKEST_LINE = 0.6
NO_CHANGE = 128
SEEDS = 10000
NOISE, TORN = range(FIRST_FREE_REGISTER, FIRST_FREE_REGISTER + 2)


def _bled(on: Canvas, shown: range, amount: Moving) -> str:
    blur, shift = f"gblur@{on.instance}", f"chromashift@{on.instance}"
    amount_on = on_frames(amount, on.fps, UNIT)

    def sigma(frame: int) -> float:
        return amount_on(frame) * BLEED_SOFTNESS * on.height

    def lag(frame: int) -> int:
        return round(amount_on(frame) * BLEED_LAG * on.height)

    sent = ""
    if isinstance(amount, list):
        blurs = sendcmd_script(
            shown, on.fps, blur, lambda frame: {"sigma": sigma(frame)}
        )
        shifts = sendcmd_script(
            shown, on.fps, shift, lambda frame: {"cbh": lag(frame), "crh": lag(frame)}
        )
        sent = f"sendcmd=c='{blurs}',sendcmd=c='{shifts}',"
    enabled = enabled_on(shown, on.fps)
    first = shown.start
    # 12 bits take all 16.7 million gbrp colours to YUV and back unchanged; 8 and 10 do not
    return (
        f"format=yuv444p12,{sent}"
        f"{blur}=sigma={sigma(first):.6f}:sigmaV=0:planes=6:{enabled},"
        f"{shift}=cbh={lag(first)}:crh={lag(first)}:edge=smear:{enabled},"
        "format=gbrp"
    )


# one round of the sine hash draws chevrons over whole numbers, so it takes two
def _random(a: str, b: str, salt: float) -> str:
    once = f"mod(abs(sin(({a})*12.9898+({b})*78.233+{salt:.4f})*43758.5453),1)"
    return f"mod(abs(sin({once}*437.585+({a})*4.898+({b})*7.23)*23421.631),1)"


class _TapePlanes:
    def __init__(self, on: Canvas, shown: range, seed: int) -> None:
        self.on = on
        self.shown = shown
        self.salt = (seed % SEEDS) * 4.581
        self.frame = f"floor(T*{on.fps}+0.5)"
        self.inside = inside_on_reel(shown, on.fps)

    def amount(self, amount: Moving) -> str:
        return f"({self.inside}*({expression(amount, self.on.fps, UNIT, 'T')}))"

    def band(self, row: str) -> str:
        travel = 1 + BAND_HEIGHT
        start = math.modf(abs(math.sin(self.salt + 1) * 43758.5453))[0] * travel
        centre = (
            f"({1 + BAND_HEIGHT / 2}-mod(T*{BAND_HEIGHTS_A_SECOND}+{start:.6f},"
            f"{travel}))"
        )
        return f"max(0,1-abs(({row})-{centre})/{BAND_HEIGHT / 2})"

    def plane(self, size: tuple[int, int], levels: str, scaled: str) -> str:
        width, height = size
        shot = range(self.on.shot_first_frame, self.shown.stop)
        return (
            f"color=c=black:s={width}x{height}:r={self.on.fps},format=gbrp,"
            f"{on_reel_time(self.on, shot)},"
            f"geq=r='{levels}':g='{levels}':b='{levels}',"
            f"{scaled},"
            f"{just_before_each_frame(self.on)}"
        )

    def unmoved(self) -> str:
        size = f"{self.on.width}x{self.on.height}"
        shot = range(self.on.shot_first_frame, self.shown.stop)
        return (
            f"color=c=black:s={size}:r={self.on.fps},format=gbrp,"
            f"lutrgb=r={NO_CHANGE}:g={NO_CHANGE}:b={NO_CHANGE},"
            f"trim=end_frame=1,loop=loop=-1:size=1,"
            f"{on_reel_time(self.on, shot)},{just_before_each_frame(self.on)}"
        )

    def noise(self, noise: Moving, tracking: Moving) -> str:
        cell = _random("X", f"Y+{self.frame}*{SCAN_LINES}", self.salt + 2)
        dropout = _random("X", f"Y+{self.frame}*{SCAN_LINES}", self.salt + 3)
        torn = _random("X", f"Y+{self.frame}*{SCAN_LINES}", self.salt + 4)
        row = f"(Y+0.5)/{SCAN_LINES}"
        levels = (
            f"st({NOISE},{self.amount(noise)});"
            f"st({TORN},{self.amount(tracking)}*{self.band(row)});"
            f"{NO_CHANGE}+ld({NOISE})*{STREAK_GRAIN_LEVELS}*(2*{cell}-1)"
            f"+{DROPOUT_LEVELS}*gt({dropout},1-{DROPOUT_SHARE}*ld({NOISE}))"
            f"+{DROPOUT_LEVELS}*gt({torn},1-{BAND_STREAK_SHARE}*ld({TORN}))"
            f"+ld({TORN})*{BAND_HAZE_LEVELS}*(1.5*{cell}-0.5)"
        )
        width = round(STREAKS_ACROSS_THE_HEIGHT * self.on.width / self.on.height)
        across = f"scale={self.on.width}:{SCAN_LINES}:flags=bilinear"
        down = f"scale={self.on.width}:{self.on.height}:flags=neighbor"
        return self.plane((max(8, width), SCAN_LINES), levels, f"{across},{down}")

    def shifts(self, wobble: Moving, tracking: Moving) -> str:
        row = f"(Y+0.5)/{SCAN_LINES}"
        slow = _random(self.frame, "1", self.salt)
        fast = _random(self.frame, "2", self.salt)
        jitter = _random("Y", self.frame, self.salt + 5)
        tear = _random("Y", self.frame, self.salt + 6)
        waves = (
            f"0.55*sin(2*PI*(3*{row}+{slow}))+0.3*sin(2*PI*(13*{row}+{fast}))"
            f"+0.15*(2*{jitter}-1)"
        )
        shift = (
            f"{self.amount(wobble)}*{WOBBLE_MOST}*({waves})"
            f"+{self.amount(tracking)}*{self.band(row)}*{TEAR_MOST}*(1.6*{tear}-0.4)"
        )
        levels = (
            f"{NO_CHANGE}+{self.on.height}"
            f"*clip({shift},-{LARGEST_SHIFT:.9f},{LARGEST_SHIFT:.9f})"
        )
        stretched = f"scale={self.on.width}:{self.on.height}:flags=bilinear"
        return self.plane((2, SCAN_LINES), f"clip(round({levels}),0,255)", stretched)

    def lines(self, amount: Moving) -> str:
        pixels_a_line = self.on.height / SCAN_LINES
        contrast = 0.0
        if pixels_a_line > 1:
            turns = math.pi / pixels_a_line
            contrast = min(1, pixels_a_line - 1) * math.sin(turns) / turns
        wave = f"cos(2*PI*{SCAN_LINES}*(Y+0.5)/{self.on.height})"
        dark = f"(0.5-{0.5 * contrast:.6f}*{wave})"
        levels = f"255*(1-{DARKEST_LINE}*{self.amount(amount)}*{dark})"
        stretched = f"scale={self.on.width}:{self.on.height}:flags=neighbor"
        return self.plane((2, self.on.height), levels, stretched)


@effect(
    examples=[
        {"bleed": 0.6, "wobble": 0.5, "lines": 0.5, "noise": 0.5, "tracking": 0.5},
        {"bleed": 0.3, "wobble": 0.1, "lines": 0.15, "noise": 0.15},
        {"tracking": [{"at": 0, "value": 1}, {"at": 0.3, "value": 0}], "seed": 4},
    ],
    by_reel_frame=True,
)
def tape(
    on: Canvas,
    bleed: Annotated[
        KeyedFraction,
        Field(description="Colour smears sideways and lags to the right: 0 is none."),
    ] = 0.5,
    wobble: Annotated[
        KeyedFraction, Field(description="Lines shift sideways a little: 0 is none.")
    ] = 0.3,
    lines: Annotated[
        KeyedFraction,
        Field(description="Darkness of the 240 scan lines: 0 is none."),
    ] = 0.3,
    noise: Annotated[
        KeyedFraction,
        Field(description="Short sideways streaks of noise: 0 is none."),
    ] = 0.3,
    tracking: Annotated[
        KeyedFraction,
        Field(description="A band of torn, noisy lines that drifts up: 0 is none."),
    ] = 0,
    seed: Annotated[int, Field(ge=0, description="The same seed, the same tape.")] = 0,
) -> str:
    """VHS tape and camcorder: smeared colour, wobbling lines, scan lines, noise and a tracking band."""
    shown = shown_frames(on)
    if not shown:
        return "null"
    planes = _TapePlanes(on, shown, seed)
    label = f"{on.instance}_tape"
    near_the_effect = enabled_around(shown, on.fps)
    chain = _bled(on, shown, bleed) if bleed != 0 else "null"
    if noise != 0 or tracking != 0:
        chain += (
            f"[{label}_a];{planes.noise(noise, tracking)}[{label}_noise];"
            f"[{label}_a][{label}_noise]blend=all_mode=grainmerge:shortest=1"
            f":eof_action=pass:{near_the_effect}"
        )
    if wobble != 0 or tracking != 0:
        chain += (
            f"[{label}_b];{planes.shifts(wobble, tracking)}[{label}_x];"
            f"{planes.unmoved()}[{label}_y];"
            f"[{label}_b][{label}_x][{label}_y]displace=edge=smear:{near_the_effect}"
            f",settb=1/{on.fps}"
        )
    if lines != 0:
        chain += (
            f"[{label}_c];{planes.lines(lines)}[{label}_lines];"
            f"[{label}_c][{label}_lines]blend=all_mode=multiply:shortest=1"
            f":eof_action=pass:{near_the_effect}"
        )
    return chain
