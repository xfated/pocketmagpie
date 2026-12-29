from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects import EFFECTS
from pocketmagpie.effects.text import (
    Align,
    Degrees,
    Duration,
    Font,
    Order,
    Part,
    Piece,
    Shutter,
    Size,
    Spacing,
    Words,
    Wrap,
    layer_without_keys,
    refuse_clashing_settings,
)
from pocketmagpie.layers import grown_text
from pocketmagpie.mattes.base import PACING, matte, refuse_pacing
from pocketmagpie.order import Seed
from pocketmagpie.rolling import ROLL_HELP, Roll
from pocketmagpie.state import UserError
from pocketmagpie.transitions.base import Window

Margin = Annotated[
    float,
    Field(
        ge=0,
        le=0.3,
        description="Grows the letters all round, part of size.",
    ),
]


ARRIVING_UNSAVED: dict[str, Any] = {
    "piece": "all",
    "gap": 0,
    "times": None,
    "order": "forward",
    "seed": 0,
    "delay": 0,
    "motion_blur": 0,
    "roll": None,
}


def _refuse_growing_pieces(settings: dict[str, Any]) -> None:
    moving = [
        name
        for name, unused in ARRIVING_UNSAVED.items()
        if name not in ("piece", "seed") and settings.get(name, unused) != unused
    ]
    if moving:
        named = ", ".join(moving)
        raise ValueError(
            f"grow can't be used with {named}. Fix: leave {named} out, or let the "
            "words arrive in one inset and grow in the next: see It rolls, then "
            "opens in the recipe Video inside a word"
        )


def _refuse_what_does_not_go_together(settings: dict[str, Any]) -> None:
    if settings["grow"]:
        _refuse_growing_pieces(settings)
    else:
        refuse_pacing(settings, "Only grow gives the text matte a pace")
    not_of_the_words = {"grow", *PACING}
    words = {k: v for k, v in settings.items() if k not in not_of_the_words}
    try:
        refuse_clashing_settings(_white_words(words))
    except UserError as error:
        raise ValueError(str(error)) from None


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
    settled=_refuse_what_does_not_go_together,
    unsaved=ARRIVING_UNSAVED,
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
        {
            "words": "GO GO",
            "font": "Helvetica",
            "size": 0.2,
            "piece": "word",
            "gap": 0.1,
        },
        {
            "words": "2026",
            "font": "Helvetica",
            "size": 0.3,
            "piece": "letter",
            "roll": {"through": "digits", "count": 2, "each": 0.07, "land": 0.14},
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
            "picture inside them fills it. ease, way, from and to shape the growth. "
            "Not with gap, times, order, delay, motion_blur or roll. piece lays "
            "the letters out as in a matte before it with that piece."
        ),
    ] = False,
    piece: Annotated[Piece, Field(description="What arrives as one.")] = "all",
    gap: Annotated[Duration, Field(description="Seconds between pieces.")] = 0,
    times: Annotated[
        list[Duration] | None,
        Field(
            description="Seconds after the matte starts when each piece arrives, in "
            "reading order, one time per piece, increasing. Replaces gap and order."
        ),
    ] = None,
    order: Annotated[
        Order,
        Field(
            description="Which piece arrives first: forward in reading order, "
            "backward from the last, random (see seed), middle from the centre "
            "outwards, edges from both ends inwards."
        ),
    ] = "forward",
    seed: Seed = 0,
    delay: Annotated[
        Duration,
        Field(description="Seconds after the matte starts before the first piece."),
    ] = 0,
    motion_blur: Annotated[
        Shutter,
        Field(
            description="Blurs rolling values along their movement. The part of a "
            "frame that the shutter is open: 0.5 is as on a film camera."
        ),
    ] = 0,
    roll: Annotated[
        Roll | None, Field(exclude_if=lambda roll: roll is None, description=ROLL_HELP)
    ] = None,
) -> str:
    """The shape of words, white where the letters are: a knockout. It is a fixed shape without grow, gap, times, delay or roll. With gap or times the pieces (piece) arrive one by one, and with roll they roll through other values until they land, then hold. The pace settings (ease, way, from, to) work only with grow and are refused without it."""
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
