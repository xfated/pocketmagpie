from pathlib import Path
from typing import Annotated

import numpy as np
from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    LUMA_AS_GREY,
    Canvas,
    Colour,
    Fraction,
    KeyedFraction,
    blend_sends_and_filter,
    colour_channels,
    effect,
    enabled_on,
    rest_of,
    shown_frames,
)
from pocketmagpie.state import State, short_fingerprint, write_atomically

PitchSize = Annotated[float, Field(ge=0.004, le=0.1)]
DotPitch = Annotated[
    PitchSize,
    Field(description="From one dot to the next, as a part of the frame's height."),
]
ScreenAngle = Annotated[
    float, Field(ge=0, le=360, description="Degrees the rows of dots are turned.")
]
Ink = Annotated[
    Colour, Field(description="Colour of the dots: black, white or #rrggbb.")
]
PaperColour = Annotated[
    Colour, Field(description="Colour between the dots: black, white or #rrggbb.")
]
SmoothShare = Annotated[
    Fraction,
    Field(
        description="How much of the smooth picture stays under the dots: 0 is dots "
        "alone, 0.4 keeps the shape of faces and fur.",
    ),
]
# The press angles of cyan, magenta and yellow, from black's at 45, keep the screens from beating.
CHANNEL_ANGLES = (-30, 30, -45)
LEAST_GAIN = 3
PITCH_PIXELS_PER_GAIN = 3
SPOT_SAMPLES = 512
SCREEN_VERSION = 1
# With a detail of 0.7, the fur of a dull kangaroo at 1080x1920 read in dots of 11 pixels.
DETAIL_BLUR_OF_HEIGHT = 3 / 960
MOST_DETAIL_GAIN = 3
# Matched by eye to the approved sample of the transitions, on frames of five real clips.
AROUND_BLUR_OF_HEIGHT = 0.06
APART_AT_FULL_CONTRAST, TONE_KEPT_AT_FULL_CONTRAST = 1.5, 0.5
LIFT_AT_FULL_CONTRAST = 18
# A blur this wide looks the same made on a copy shrunk until it is 8 pixels, and is faster.
BLUR_PIXELS_ON_THE_SHRUNK_COPY = 8
LocalContrast = Annotated[
    Fraction,
    Field(
        description="How much each light and dark is pushed away from the tones "
        "round it before it is printed, so that a face stands out from what is "
        "behind it. 0 leaves it.",
    ),
]
FineDetail = Annotated[
    Fraction,
    Field(
        description="How much the picture's fine detail is brought up before it is "
        "printed, so that fur and faces read in the dots. 0 leaves it.",
    ),
]


def _spot(across: np.ndarray, down: np.ndarray) -> np.ndarray:
    return np.cos(2 * np.pi * across) + np.cos(2 * np.pi * down)


def _evenly_spread_thresholds(
    width: int, height: int, pitch: float, angle: float, margin: float
) -> np.ndarray:
    y, x = np.mgrid[:height, :width] + 0.5
    turn = np.radians(angle)
    across = (x * np.cos(turn) + y * np.sin(turn)) / pitch
    down = (y * np.cos(turn) - x * np.sin(turn)) / pitch
    cell = np.arange(SPOT_SAMPLES) / SPOT_SAMPLES
    ranked = np.sort(_spot(cell, cell[:, None]), axis=None)
    levels = np.linspace(0, 255, ranked.size)
    even = np.interp(_spot(across, down), ranked, levels)
    screen: np.ndarray = even.clip(margin, 255 - margin).round().astype(np.uint8)
    return screen


def _screen(
    size: tuple[int, int],
    pitch: float,
    angles: list[float],
    margin: float,
    cache: Path,
) -> Path:
    width, height = size
    made_from = [SCREEN_VERSION, width, height, pitch, angles, margin]
    path = cache / f"screen-{short_fingerprint(made_from, 16)}.ppm"
    if not path.exists():
        planes = np.dstack(
            [
                _evenly_spread_thresholds(width, height, pitch, angle, margin)
                for angle in angles
            ]
        )
        header = f"P6\n{width} {height}\n255\n".encode()
        write_atomically(path, lambda file: file.write(header + planes.tobytes()))
    return path


def _paper_share(gain: float) -> str:
    return f"clip((val-128)*{gain:.6f}/255+0.5,0,1)"


def _flat_inked(ink: list[int], paper: list[int]) -> str:
    return ":".join(
        f"{plane}='{low}.5+({high - low})*val/255'"
        for plane, low, high in zip("rgb", ink, paper, strict=True)
    )


def _inked(gain: float, ink: list[int], paper: list[int]) -> str:
    return ":".join(
        f"{plane}='{low}.5+({high - low})*{_paper_share(gain)}'"
        for plane, low, high in zip("rgb", ink, paper, strict=True)
    )


def _detailed(name: str, detail: float, sigma: float, when: str) -> str:
    enabled = f":{when}" if when else ""
    gain = f"'clip((val-128)*{detail * MOST_DETAIL_GAIN:.4f}+128,0,255)'"
    return (
        f",split=3[{name}_base][{name}_sharp][{name}_soft];"
        f"[{name}_soft]gblur=sigma={sigma:.4f}{enabled}[{name}_blurred];"
        f"[{name}_sharp][{name}_blurred]blend=all_mode=grainextract{enabled},"
        f"lutrgb=r={gain}:g={gain}:b={gain}{enabled}[{name}_fine];"
        f"[{name}_base][{name}_fine]blend=all_mode=grainmerge{enabled}"
    )


def _locally_contrasted(
    name: str,
    contrast: float,
    size: tuple[int, int],
    frame_height: int,
    when: str,
) -> str:
    enabled = f":{when}" if when else ""
    sigma = AROUND_BLUR_OF_HEIGHT * frame_height
    shrink = max(1, round(sigma / BLUR_PIXELS_ON_THE_SHRUNK_COPY))
    width, height = size
    small = f"{max(1, round(width / shrink))}:{max(1, round(height / shrink))}"
    apart = 1 + APART_AT_FULL_CONTRAST * contrast
    kept = 1 - TONE_KEPT_AT_FULL_CONTRAST * contrast
    lift = 128 + LIFT_AT_FULL_CONTRAST * contrast
    level = f"'clip((x-y)*{apart:.6f}+(y-128)*{kept:.6f}+{lift + 0.5:.6f},0,255)'"
    return (
        f",split[{name}_near][{name}_far];"
        f"[{name}_far]scale={small}:flags=area,"
        f"gblur=sigma={sigma / shrink:.4f}:steps=3{enabled},"
        f"scale={width}:{height}:flags=bilinear,format=gbrp[{name}_around];"
        f"[{name}_near][{name}_around]lut2=c0={level}:c1={level}:c2={level}{enabled}"
    )


def _screened(
    name: str,
    screen: Path,
    fps: float,
    gain: float,
    tones: str,
    dots: list[int],
    paper: list[int],
    grey: float,
    first_frame: int = 0,
    when: str = "",
) -> str:
    enabled = f":{when}" if when else ""
    smooth = f",split[{name}_grey][{name}_smooth]" if grey else f"[{name}_grey]"
    chain = (
        f"{colours.movie_filter(screen)},format=gbrp,settb=1/{fps}"
        f",setpts={first_frame}[{name}_screen];"
        f"[{name}_tone]{tones}{smooth};"
        f"[{name}_grey][{name}_screen]blend=all_mode=grainextract{enabled},"
        f"lutrgb={_inked(gain, dots, paper)}{enabled}"
    )
    if not grey:
        return chain
    return (
        f"{chain}[{name}_dots];"
        f"[{name}_smooth]lutrgb={_flat_inked(dots, paper)}{enabled}[{name}_flat];"
        f"[{name}_flat][{name}_dots]blend=all_mode=normal:all_opacity={grey:.6f}{enabled}"
    )


def _gain(pitch: float) -> float:
    return max(LEAST_GAIN, pitch / PITCH_PIXELS_PER_GAIN)


class Print(State):
    size: DotPitch = 0.006
    angle: ScreenAngle = 45
    ink: Ink = "#1c1a18"
    paper: PaperColour = "#ece6da"
    grey: SmoothShare = 0.4
    contrast: LocalContrast = 0.6
    detail: FineDetail = 0.4


def print_filters(
    made: Print,
    size: tuple[int, int],
    frame_height: int,
    fps: float,
    cache: Path,
    name: str,
) -> str:
    pitch = made.size * frame_height
    gain = _gain(pitch)
    screen = _screen(size, pitch, [made.angle] * 3, 128 / gain, cache)
    dots, paper = colour_channels(made.ink), colour_channels(made.paper)
    tones = LUMA_AS_GREY
    if made.contrast:
        tones += _locally_contrasted(name, made.contrast, size, frame_height, "")
    if made.detail:
        sigma = DETAIL_BLUR_OF_HEIGHT * frame_height
        tones += _detailed(name, made.detail, sigma, "")
    chain = _screened(name, screen, fps, gain, tones, dots, paper, made.grey)
    return f"null[{name}_tone];{chain}"


@effect(
    examples=[
        {"size": 0.04},
        {"size": 0.03, "colour": True, "strength": 0.8},
        {"ink": "#1a2a6c", "paper": "#f4ecd8", "angle": 15},
        {"size": 0.006, "grey": 0.4, "detail": 0.7},
    ]
)
def halftone(
    on: Canvas,
    size: DotPitch = 0.015,
    angle: ScreenAngle = 45,
    ink: Ink = "black",
    paper: PaperColour = "white",
    strength: Annotated[
        KeyedFraction, Field(description="How much of the print covers the shot.")
    ] = 1,
    colour: Annotated[
        bool,
        Field(
            description="Keep the shot's colours, in dots of three screens on the "
            "paper; ink is then not used."
        ),
    ] = False,
    grey: Annotated[SmoothShare, Field(exclude_if=lambda grey: grey == 0)] = 0,
    contrast: Annotated[
        LocalContrast, Field(exclude_if=lambda contrast: contrast == 0)
    ] = 0,
    detail: Annotated[FineDetail, Field(exclude_if=lambda detail: detail == 0)] = 0,
) -> str:
    """Print the shot as dots, like a newspaper or a comic."""
    shown = shown_frames(on)
    if not shown or strength == 0:
        return "null"
    name = on.instance
    when = enabled_on(shown, on.fps)
    pitch = size * on.height
    gain = _gain(pitch)
    angles = [angle + turn if colour else angle for turn in CHANNEL_ANGLES]
    screen = _screen((on.width, on.height), pitch, angles, 128 / gain, on.cache)
    tones = "null" if colour else f"{LUMA_AS_GREY}:{when}"
    if contrast:
        tones += _locally_contrasted(
            name, contrast, (on.width, on.height), on.height, when
        )
    if detail:
        sigma = DETAIL_BLUR_OF_HEIGHT * on.height
        tones += _detailed(name, detail, sigma, when)
    dots = [0, 0, 0] if colour else colour_channels(ink)
    sent, mix = blend_sends_and_filter(on, "normal", rest_of(strength), f":{when}")
    printed = _screened(
        name,
        screen,
        on.fps,
        gain,
        tones,
        dots,
        colour_channels(paper),
        grey,
        on.shot_first_frame,
        when,
    )
    return (
        f"split=2[{name}_shot][{name}_tone];"
        f"{printed},"
        f"{sent}null[{name}_print];"
        f"[{name}_shot][{name}_print]{mix}"
    )
