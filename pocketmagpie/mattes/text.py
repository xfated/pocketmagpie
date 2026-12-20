from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects import EFFECTS
from pocketmagpie.effects.text import (
    Align,
    Degrees,
    Font,
    Part,
    Size,
    Spacing,
    Words,
    Wrap,
    still_layer,
)
from pocketmagpie.mattes.base import UNSAVED_DEFAULTS, matte
from pocketmagpie.transitions.base import Window

PACING = ("ease", "way", "from", "to")
Margin = Annotated[
    float,
    Field(
        ge=0,
        le=0.3,
        description="Grows the letters all round, part of size.",
    ),
]


def _fixed_shape(settings: dict[str, Any]) -> None:
    for name in PACING:
        if settings[name] != UNSAVED_DEFAULTS[name]:
            raise ValueError(
                f"The text matte is a fixed shape, so {name} would change nothing. "
                "Fix: leave the pace out"
            )


def _white_words(matte_settings: dict[str, Any]) -> dict[str, Any]:
    margin = matte_settings.pop("margin")
    drawn = EFFECTS["text"].settings.model_validate(
        {
            **matte_settings,
            "colour": "white",
            "outline": margin,
            "outline_colour": "white",
        }
    )
    return dict(drawn)


@matte(
    settled=_fixed_shape,
    examples=[
        {"words": "ME", "font": "Helvetica", "size": 0.3},
        {
            "words": "NO\nWAY",
            "font": "Helvetica",
            "size": 0.2,
            "x": 0.3,
            "y": 0.6,
            "angle": -8,
            "margin": 0.06,
        },
    ],
)
def text(
    on: Window,
    words: Words,
    font: Font,
    size: Size,
    x: Annotated[
        Part, Field(description="Middle of the text, part of the width.")
    ] = 0.5,
    y: Annotated[
        Part, Field(description="Middle of the text, part of the height.")
    ] = 0.5,
    angle: Annotated[Degrees, Field(description="Degrees, clockwise.")] = 0,
    spacing: Spacing = 0,
    wrap: Wrap = 0.9,
    align: Align = "middle",
    margin: Margin = 0,
) -> str:
    """The shape of words, white where the letters are: a knockout. It is a fixed shape, so the pace settings (ease, way, from, to) change nothing and are refused."""
    settings = {**locals()}
    del settings["on"]
    made = still_layer(
        _white_words(settings), (on.width, on.height), on.fps, on.frames, on.cache
    )
    return f"{colour.movie_filter(made)},alphaextract,format=gray,trim=end_frame={on.frames}"
