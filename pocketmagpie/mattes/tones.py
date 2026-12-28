from typing import Annotated, Any

from pydantic import Field

from pocketmagpie.insets import Inset
from pocketmagpie.mattes.base import matte, refuse_pacing
from pocketmagpie.tones import (
    TONES_VERSION,
    HueRange,
    LightRange,
    SaturationRange,
    Softness,
    Tones,
    picked_filter,
)
from pocketmagpie.transitions.base import Window


def _picks_something(settings: dict[str, Any]) -> None:
    refuse_pacing(settings, "The tones matte follows the picture")
    Tones.model_validate({name: settings[name] for name in Tones.model_fields})


def _cells_problem(settings: dict[str, Any], inset: Inset, fps: float) -> str | None:
    if any(mask.matte == "tones" and mask.cells for mask in inset.mattes):
        return "the tones matte can't be rounded to cells. Fix: leave out cells"
    return None


Specks = Annotated[
    float,
    Field(
        ge=0,
        le=0.05,
        exclude_if=lambda thinness: thinness == 0,
        description="Parts of the pick thinner than this go, a part of the picture's "
        "height. A part that is thick enough somewhere stays whole, with its thin ends.",
    ),
]
Holes = Annotated[
    float,
    Field(
        ge=0,
        le=0.05,
        exclude_if=lambda thinness: thinness == 0,
        description="Gaps in the pick thinner than this are filled, a part of the "
        "picture's height.",
    ),
]
Growth = Annotated[
    float,
    Field(
        ge=-0.003,
        le=0.003,
        exclude_if=lambda grown: grown == 0,
        description="Moves the pick's edge out, or in when below 0, a part of the "
        "picture's height. Growing hides a rim of the old background and eats thin "
        "gaps such as between leaves.",
    ),
]


def _pixels(part: float, height: int) -> int:
    return max(1, round(abs(part) * height)) if part else 0


# hysteresis puts out its second stream's values, only where they are above the threshold
# and joined to something of the first.
def _without_thin_parts(label: str, reach: int) -> str:
    return (
        f",split[{label}_all][{label}_seed];"
        f"[{label}_seed]lut=y='if(gt(val,127),255,0)',avgblur={reach},"
        f"lut=y='if(gte(val,250),255,0)'[{label}_thick];"
        f"[{label}_thick][{label}_all]hysteresis=threshold=10"
    )


def _moved_edge(pixels: int, grows: bool) -> str:
    way = "dilation" if grows else "erosion"
    around_then_beside = (way, f"{way}=coordinates=90")
    return "".join(f",{around_then_beside[n % 2]}" for n in range(pixels))


def _cleaned(label: str, height: int, specks: float, holes: float, grow: float) -> str:
    chain = ""
    if holes:
        filled = _without_thin_parts(f"{label}_holes", _pixels(holes / 2, height))
        chain += f",negate{filled},negate"
    if specks:
        chain += _without_thin_parts(f"{label}_specks", _pixels(specks / 2, height))
    return chain + _moved_edge(_pixels(grow, height), grow > 0)


@matte(
    settled=_picks_something,
    for_inset=_cells_problem,
    inset_only="it is made from the inset's own picture",
    made_from_the_picture=True,
    version=TONES_VERSION,
    examples=[
        {"light": [0.6, 1]},
        {"hue": [190, 240], "saturation": [0.2, 1], "soft": 0.15},
    ],
)
def tones(
    on: Window,
    light: LightRange = None,
    hue: HueRange = None,
    saturation: SaturationRange = None,
    soft: Softness = 0.1,
    specks: Specks = 0,
    holes: Holes = 0,
    grow: Growth = 0,
) -> str:
    """The parts of the inset's own picture that are in every range given, by light, hue or saturation, before any grade. With invert, everything else, such as the land without its blue sky, to lay over another sky or over a title."""
    key = Tones(light=light, hue=hue, saturation=saturation, soft=soft)
    cleaned = _cleaned(on.label, on.height, specks, holes, grow)
    return f"{picked_filter(on.cache, key)}{cleaned}"
