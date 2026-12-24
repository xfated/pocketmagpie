from pathlib import Path
from typing import Annotated, Self

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field, field_validator, model_validator

from pocketmagpie import colour
from pocketmagpie.colour import GRADE_LUT_POINTS, LUMA
from pocketmagpie.state import State, short_fingerprint

# Raise ZONES_VERSION with it: grade zones pick with the same maths.
TONES_VERSION = 1
HUE_FALLOFF_DEGREES = 180
GREY_CHROMA = 0.02
COLOURED_CHROMA = 0.1

Level = Annotated[float, Field(ge=0, le=1)]
Degrees = Annotated[float, Field(ge=0, le=360)]
Values = NDArray[np.float64]
LightRange = Annotated[
    tuple[Level, Level] | None,
    Field(description="[low, high] of the light, 0 black to 1 white."),
]
HueRange = Annotated[
    tuple[Degrees, Degrees] | None,
    Field(
        description="[from, to] in degrees: 0 red, 120 green, 240 blue. It may wrap, "
        "such as [330, 30]."
    ),
]
SaturationRange = Annotated[
    tuple[Level, Level] | None,
    Field(description="[low, high], 0 grey to 1 pure colour."),
]
Softness = Annotated[
    float, Field(ge=0.02, le=1, description="How gradual the edges of a range are.")
]


class Tones(State):
    light: LightRange = None
    hue: HueRange = None
    saturation: SaturationRange = None
    soft: Softness = 0.1

    @field_validator("light", "saturation")
    @classmethod
    def _rising(cls, pair: tuple[float, float] | None) -> tuple[float, float] | None:
        if pair and pair[0] >= pair[1]:
            raise ValueError(
                f"{list(pair)} picks nothing. Fix: give [low, high] with low below high"
            )
        return pair

    @field_validator("hue")
    @classmethod
    def _an_arc(cls, pair: tuple[float, float] | None) -> tuple[float, float] | None:
        if pair and pair[0] == pair[1]:
            raise ValueError(
                f"{list(pair)} is no range of hues. Fix: give two different ends, such "
                "as [200, 250]"
            )
        return pair

    @model_validator(mode="after")
    def _picks_something(self) -> Self:
        if not (self.light or self.hue or self.saturation):
            raise ValueError(
                "the key picks everything. Fix: give light, hue or saturation"
            )
        return self


def _smooth(x: Values) -> Values:
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


def _in_range(value: Values, ends: tuple[float, float], soft: float) -> Values:
    low, high = ends
    found = np.ones_like(value)
    if low > 0:
        found *= _smooth((value - (low - soft)) / soft)
    if high < 1:
        found *= _smooth((high + soft - value) / soft)
    return found


def _hue_and_saturation(rgb: Values) -> tuple[Values, Values]:
    flat = rgb.astype(np.float32).reshape(-1, 1, 3)
    hsv = cv2.cvtColor(flat, cv2.COLOR_RGB2HSV).reshape(rgb.shape).astype(np.float64)
    return hsv[..., 0], hsv[..., 1]


def _near_hue(hue: Values, ends: tuple[float, float], soft: float) -> Values:
    start, end = ends
    width = end - start if end > start else end - start + 360
    past = (hue - start) % 360
    outside = np.where(past <= width, 0, np.minimum(past - width, 360 - past))
    return _smooth(1 - outside / (soft * HUE_FALLOFF_DEGREES))


def picked(rgb: Values, key: Tones) -> Values:
    hue, saturation = _hue_and_saturation(rgb)
    found = np.ones(rgb.shape[:-1])
    if key.light:
        found *= _in_range(rgb @ LUMA, key.light, key.soft)
    if key.saturation:
        found *= _in_range(saturation, key.saturation, key.soft)
    if key.hue:
        chroma = np.ptp(rgb, axis=-1)
        coloured = (chroma - GREY_CHROMA) / (COLOURED_CHROMA - GREY_CHROMA)
        found *= np.clip(coloured, 0, 1)
        found *= _near_hue(hue, key.hue, key.soft)
    return found


def picked_filter(cache: Path, key: Tones) -> str:
    wanted = [TONES_VERSION, GRADE_LUT_POINTS, key.model_dump()]
    path = colour.cube_file(
        cache / f"picked-{short_fingerprint(wanted, 24)}.cube",
        lambda grid: np.repeat(picked(grid, key)[:, None], 3, axis=1),
    )
    return f"format=gbrp16le,{colour.lut_filter(path)},format=gray"
