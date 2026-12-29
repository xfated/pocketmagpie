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
    layer_without_keys,
)
from pocketmagpie.layers import grown_text
from pocketmagpie.mattes.base import matte, refuse_pacing
from pocketmagpie.transitions.base import Window

Margin = Annotated[
    float,
    Field(
        ge=0,
        le=0.3,
        description="Grows the letters all round, part of size.",
    ),
]


def _fixed_shape_unless_grown(settings: dict[str, Any]) -> None:
    if not settings["grow"]:
        refuse_pacing(settings, "The text matte is a fixed shape without grow")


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
    settled=_fixed_shape_unless_grown,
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
        {
            "words": "GO",
            "font": "Helvetica",
            "size": 0.3,
            "grow": True,
            "ease": "cubic-in",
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
    grow: Annotated[
        bool,
        Field(
            description="The words grow until one letter covers the frame, so the "
            "picture inside them fills it. ease, way, from and to shape the growth."
        ),
    ] = False,
) -> str:
    """The shape of words, white where the letters are: a knockout. It is a fixed shape unless grow is true; without grow the pace settings (ease, way, from, to) change nothing and are refused."""
    settings = {**locals()}
    del settings["on"], settings["grow"]
    words_drawn = _white_words(settings)
    frame = (on.width, on.height)
    if grow:
        large = grown_text.large_size(frame)
        drawing = layer_without_keys(words_drawn, large, on.fps, 1, on.cache)
        made = grown_text.layer(drawing, frame, on.fps, on.frames, on.pace, on.cache)
        read = "format=gray"
    else:
        made = layer_without_keys(words_drawn, frame, on.fps, on.frames, on.cache)
        read = "alphaextract,format=gray"
    return f"{colour.movie_filter(made)},{read},trim=end_frame={on.frames}"
