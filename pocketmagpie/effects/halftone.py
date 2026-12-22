import hashlib
from pathlib import Path
from typing import Annotated

import numpy as np
from pydantic import Field

from pocketmagpie import colour as colours
from pocketmagpie.effects.base import (
    FINE_TIME_BASE,
    LUMA_AS_GREY,
    Canvas,
    Colour,
    KeyedFraction,
    colour_channels,
    effect,
    enabled_on,
    shown_frames,
)
from pocketmagpie.effects.colour_map import (
    blend_sends_and_filter,
    rest_of,
)
from pocketmagpie.state import write_atomically

PitchSize = Annotated[float, Field(ge=0.004, le=0.1)]
# The press angles of cyan, magenta and yellow, from black's at 45, keep the screens from beating.
CHANNEL_ANGLES = (-30, 30, -45)
LEAST_GAIN = 3
PITCH_PIXELS_PER_GAIN = 3
SPOT_SAMPLES = 512
SCREEN_VERSION = 1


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


def _screen(on: Canvas, pitch: float, angles: list[float], margin: float) -> Path:
    facts = f"{SCREEN_VERSION} {on.width}x{on.height} {pitch:.6f} {angles} {margin:.6f}"
    path = on.cache / f"screen-{hashlib.sha256(facts.encode()).hexdigest()[:16]}.ppm"
    if not path.exists():
        planes = np.dstack(
            [
                _evenly_spread_thresholds(on.width, on.height, pitch, angle, margin)
                for angle in angles
            ]
        )
        header = f"P6\n{on.width} {on.height}\n255\n".encode()
        write_atomically(path, lambda file: file.write(header + planes.tobytes()))
    return path


def _paper_share(gain: float) -> str:
    return f"clip((val-128)*{gain:.6f}/255+0.5,0,1)"


def _inked(gain: float, ink: list[int], paper: list[int]) -> str:
    return ":".join(
        f"{plane}='{low}.5+({high - low})*{_paper_share(gain)}'"
        for plane, low, high in zip("rgb", ink, paper, strict=True)
    )


@effect(
    examples=[
        {"size": 0.04},
        {"size": 0.03, "colour": True, "strength": 0.8},
        {"ink": "#1a2a6c", "paper": "#f4ecd8", "angle": 15},
    ]
)
def halftone(
    on: Canvas,
    size: Annotated[
        PitchSize,
        Field(description="From one dot to the next, as a part of the frame's height."),
    ] = 0.015,
    angle: Annotated[
        float, Field(ge=0, le=360, description="Degrees the rows of dots are turned.")
    ] = 45,
    ink: Annotated[
        Colour, Field(description="Colour of the dots: black, white or #rrggbb.")
    ] = "black",
    paper: Annotated[
        Colour, Field(description="Colour between the dots: black, white or #rrggbb.")
    ] = "white",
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
) -> str:
    """Print the shot as dots, like a newspaper or a comic."""
    shown = shown_frames(on)
    if not shown or strength == 0:
        return "null"
    name = on.instance
    when = enabled_on(shown, on.fps)
    pitch = size * on.height
    gain = max(LEAST_GAIN, pitch / PITCH_PIXELS_PER_GAIN)
    angles = [angle + turn if colour else angle for turn in CHANNEL_ANGLES]
    screen = _screen(on, pitch, angles, 128 / gain)
    tones = "null" if colour else f"{LUMA_AS_GREY}:{when}"
    dots = [0, 0, 0] if colour else colour_channels(ink)
    sent, mix = blend_sends_and_filter(on, "normal", rest_of(strength), f":{when}")
    return (
        f"split=2[{name}_shot][{name}_tone];"
        f"{colours.movie_filter(screen)},format=gbrp,{FINE_TIME_BASE}"
        f",setpts={on.shot_first_frame}/{on.fps}/TB[{name}_screen];"
        f"[{name}_tone]{tones}[{name}_grey];"
        f"[{name}_grey][{name}_screen]blend=all_mode=grainextract:{when},"
        f"lutrgb={_inked(gain, dots, colour_channels(paper))}:{when},"
        f"{sent}null[{name}_print];"
        f"[{name}_shot][{name}_print]{mix}"
    )
