import unicodedata
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Any, Literal, cast, get_args

from pydantic import AfterValidator, Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    Colour,
    KeyedColour,
    colour_on_frames,
    covered_frames,
    effect,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.keys import EASES_LISTED, Ease, Key, Keyed, ease_rises, on_frames
from pocketmagpie.layers import text as drawing
from pocketmagpie.order import Seed
from pocketmagpie.state import Seconds, UserError

Alignment = Literal["left", "middle", "right"]
Piece = Literal["all", "line", "word", "letter"]
OldEase = Literal["none", "power1", "power2", "power3", "power4"]
Order = Literal["forward", "backward", "random", "middle", "edges"]
Part = Annotated[float, Field(ge=-2, le=2)]
Duration = Annotated[Seconds, Field(ge=0, le=60)]
Degrees = Annotated[float, Field(ge=-360, le=360)]
MOST_FONTS = 12
Blur = Annotated[float, Field(ge=0, le=0.1)]
Scale = Annotated[float, Field(ge=0, le=10)]
POSITION = Keyed(-2, 2)
KeyedPart = Annotated[float | list[Key], POSITION]
SEAMS = {"Mn", "Me", "Cf"}
SLACK = 1e-6


def _some_words(words: str) -> str:
    if not words.strip():
        raise ValueError("words are only spaces")
    return words


def _installed(name: str) -> str:
    try:
        drawing.installed_font(name)
    except UserError as error:
        raise ValueError(str(error)) from None
    return name


Words = Annotated[
    str,
    Field(min_length=1, max_length=500, description="Use \\n for a new line."),
    AfterValidator(_some_words),
]
Font = Annotated[
    str,
    Field(description="Installed on this Mac: pmag fonts."),
    AfterValidator(_installed),
]
Size = Annotated[float, Field(gt=0, le=1, description="Part of the video's height.")]
Wrap = Annotated[
    float, Field(gt=0, le=1, description="Widest line, part of the width.")
]
Align = Annotated[Alignment, Field(description="Of the lines.")]
Spacing = Annotated[
    float, Field(ge=-0.5, le=2, description="Between letters, part of size.")
]


def pieces_of(words: str, piece: Piece) -> int:
    letters = "".join(words.split())
    return {
        "all": 1,
        "line": words.count("\n") + 1,
        "word": len(words.split()),
        "letter": sum(unicodedata.category(c) not in SEAMS for c in letters),
    }[piece]


def _arrival_seconds(on: Canvas, settings: dict[str, Any]) -> list[float]:
    piece, times, gap = settings["piece"], settings["times"], settings["gap"]
    pieces = pieces_of(settings["words"], piece)
    if times is not None:
        if piece == "letter":
            raise UserError(
                "times cannot count letters the way the page does. "
                "Fix: use piece word or line, or gap"
            )
        if len(times) != pieces:
            raise UserError(
                f"The text has {pieces} pieces and times has {len(times)} times. "
                "Fix: give one time for each piece"
            )
        if any(later <= earlier for earlier, later in pairwise(times)):
            raise UserError("times must be increasing, one after the other")
        if gap != 0 or settings["order"] != "forward":
            raise UserError(
                "times replaces gap and order. Fix: leave gap at 0 and order at forward"
            )
    if settings["one_at_a_time"] and pieces == 1:
        raise UserError(
            "one_at_a_time has nothing to swap in a single piece. "
            "Fix: set piece to line, word or letter"
        )
    arrivals = _starts(settings)
    in_time, out_time = settings["in_time"], settings["out_time"]
    if settings["one_at_a_time"]:
        for n, (earlier, later) in enumerate(pairwise(arrivals)):
            whole_frames = round(later * on.fps) - round(earlier * on.fps)
            if whole_frames < 1 or later - earlier < in_time + out_time - SLACK:
                raise UserError(
                    f"With one_at_a_time each piece must arrive and leave before the "
                    f"next: the step from arrival {n + 1} to {n + 2} is "
                    f"{later - earlier:.2f} s, and it needs in_time + out_time "
                    f"({in_time + out_time:.2f} s) and at least one frame. "
                    "Fix: a longer step, or shorter in_time and out_time"
                )
    needed = arrivals[-1] + in_time + out_time
    available = (len(covered_frames(on)) - 1) / on.fps
    if needed > available + SLACK:
        raise UserError(
            f"The text is too long for its time: its {pieces} pieces need "
            f"{needed:.2f} s from the last arrival, in_time and out_time, and the "
            f"effect has {available:.2f} s. Fix: make the effect longer, or these "
            "times shorter"
        )
    return arrivals


def _leave_ends(
    settings: dict[str, Any], arrivals: list[float], last: float
) -> list[float | None]:
    leaves_together = settings["times"] is not None
    ends: list[float | None] = []
    for rank, start in enumerate(arrivals):
        if settings["one_at_a_time"]:
            following = arrivals[rank + 1 :]
            ends.append(following[0] if following else last)
        elif leaves_together:
            ends.append(last)
        else:
            ends.append(last - (arrivals[-1] - start))
    if settings["out_time"] > 0:
        return ends
    return [
        end if settings["one_at_a_time"] and rank < len(ends) - 1 else None
        for rank, end in enumerate(ends)
    ]


DRAWN_AS_OLD_EASE: dict[str, str] = {
    **{old: old for old in get_args(OldEase)},
    "linear": "none",
    "cubic-out": "power2",
}


def _page_ease(ease: Ease | OldEase) -> str | list[float]:
    if isinstance(ease, str) and ease in DRAWN_AS_OLD_EASE:
        return DRAWN_AS_OLD_EASE[ease]
    return ease_rises(cast(Ease, ease))


def _paced(
    settings: dict[str, Any], fps: float, frames: int, starts: list[float]
) -> dict[str, Any]:
    last = (frames - 1) / fps
    return {
        **settings,
        "ease": _page_ease(settings["ease"]),
        "starts": starts,
        "leave_ends": _leave_ends(settings, starts, last),
    }


def _starts(settings: dict[str, Any]) -> list[float]:
    if settings["times"] is not None:
        return list(settings["times"])
    pieces = pieces_of(settings["words"], settings["piece"])
    return [n * settings["gap"] for n in range(pieces)]


def layer_settings(settings: dict[str, Any], on: Canvas) -> dict[str, Any]:
    covered = covered_frames(on)
    made = dict(settings)
    for name in ("x", "y"):
        if isinstance(settings[name], list):
            at = on_frames(settings[name], on.fps, POSITION)
            made[name] = [at(frame) for frame in covered]
    if isinstance(settings["colour"], list):
        made["colour"] = colour_on_frames(settings["colour"], on.fps, covered)
    return _paced(made, on.fps, len(covered), _starts(settings))


def still_layer(
    settings: dict[str, Any],
    size: tuple[int, int],
    fps: float,
    frames: int,
    cache: Path,
) -> Path:
    page = _paced(settings, fps, frames, _starts(settings))
    return drawing.layer(page, size, fps, frames, cache)


@effect(
    examples=[
        {"words": "Hello", "font": "Helvetica", "size": 0.08, "colour": "white"},
        {
            "words": "Slow down",
            "font": "Helvetica",
            "size": 0.08,
            "colour": "white",
            "piece": "word",
            "gap": 0.1,
            "in_time": 0.15,
            "from_y": 0.04,
        },
        {
            "words": "SHUFFLE",
            "font": "Helvetica",
            "size": 0.08,
            "colour": "white",
            "piece": "letter",
            "gap": 0.02,
            "in_time": 0.1,
            "order": "random",
            "seed": 3,
            "from_scale": 1.6,
        },
        {
            "words": "ARCH",
            "font": "Helvetica",
            "size": 0.1,
            "colour": "#ffd400",
            "piece": "letter",
            "gap": 0.03,
            "in_time": 0.1,
            "curve": 120,
            "outline": 0.04,
            "shadow": 0.6,
        },
        {
            "words": "The end",
            "font": "Helvetica",
            "size": 0.07,
            "colour": "white",
            "y": 0.3,
            "in_time": 0.1,
            "out_time": 0.1,
            "from_y": 0.03,
            "to_y": -0.03,
        },
    ]
)
def text(
    on: Canvas,
    words: Words,
    font: Font,
    size: Size,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)],
    colour_to: Annotated[
        Colour | None,
        Field(
            description="A second colour: the fill runs from colour to this one "
            "across each piece (across each letter with a curve, and across the whole "
            "text with piece all). A keyed colour is the first stop. An outline is "
            "drawn over the fill, so it covers the fill's inner half: keep it thin."
        ),
    ] = None,
    gradient_angle: Annotated[
        Degrees,
        Field(
            description="CSS degrees of the gradient: 180 runs from colour at the "
            "top to colour_to at the bottom, 90 from the left to the right."
        ),
    ] = 180,
    fonts: Annotated[
        tuple[Annotated[str, AfterValidator(_installed)], ...],
        Field(
            max_length=MOST_FONTS,
            description="Other installed fonts (pmag fonts): the text swaps through "
            "font and then these, one every font_every seconds, from the effect's start.",
        ),
    ] = (),
    font_every: Annotated[
        float, Field(gt=0, le=10, description="Seconds each font stays, with fonts.")
    ] = 0.1,
    x: Annotated[
        KeyedPart, Field(description="Middle of the text, part of the width.")
    ] = 0.5,
    y: Annotated[
        KeyedPart, Field(description="Middle of the text, part of the height.")
    ] = 0.5,
    wrap: Wrap = 0.9,
    align: Align = "middle",
    angle: Annotated[Degrees, Field(description="Degrees, clockwise.")] = 0,
    curve: Annotated[
        Degrees,
        Field(
            description="Degrees of a circle that each line spans: 0 is straight, "
            "positive bows the middle up like an arch."
        ),
    ] = 0,
    spacing: Spacing = 0,
    outline: Annotated[
        float, Field(ge=0, le=0.3, description="Width, part of size.")
    ] = 0,
    outline_colour: Annotated[Colour, Field(description="Of the outline.")] = "black",
    shadow: Annotated[
        float, Field(ge=0, le=1, description="Strength: 0 is none, 1 is solid.")
    ] = 0,
    shadow_x: Annotated[
        float, Field(ge=-0.2, le=0.2, description="Part of the height.")
    ] = 0,
    shadow_y: Annotated[
        float, Field(ge=-0.2, le=0.2, description="Part of the height.")
    ] = 0.02,
    shadow_blur: Annotated[
        Blur, Field(description="Of the shadow, part of the height.")
    ] = 0.01,
    shadow_colour: Annotated[Colour, Field(description="Of the shadow.")] = "black",
    piece: Annotated[
        Piece,
        Field(
            description="What arrives and leaves as one. The check that the text "
            "fits its time counts letters in an approximate way, so it can be off "
            "by a mark."
        ),
    ] = "all",
    gap: Annotated[Duration, Field(description="Seconds between pieces.")] = 0,
    times: Annotated[
        list[Duration] | None,
        Field(
            description="Seconds after the effect starts when each piece arrives, in "
            "reading order, one time per piece, increasing. Replaces gap and order, "
            "and the pieces leave together at the end."
        ),
    ] = None,
    one_at_a_time: Annotated[
        bool,
        Field(
            description="Each piece shows alone at the text's spot and leaves as the "
            "next one arrives. The last stays to the end. Needs a piece other than "
            "all, and each step between pieces at least in_time + out_time."
        ),
    ] = False,
    order: Annotated[
        Order,
        Field(
            description="Which piece arrives first: forward in reading order, "
            "backward from the last, random (see seed), middle from the centre "
            "outwards, edges from both ends inwards. They leave in the same order."
        ),
    ] = "forward",
    seed: Seed = 0,
    in_time: Annotated[
        Duration, Field(description="Seconds for a piece to arrive.")
    ] = 0,
    out_time: Annotated[
        Duration, Field(description="Seconds for a piece to leave.")
    ] = 0,
    fade: Annotated[bool, Field(description="Fade while arriving and leaving.")] = True,
    from_x: Annotated[
        Part, Field(description="Arrive from here, part of the width.")
    ] = 0,
    from_y: Annotated[
        Part, Field(description="Arrive from here, part of the height.")
    ] = 0,
    to_x: Annotated[Part, Field(description="Leave to here, part of the width.")] = 0,
    to_y: Annotated[Part, Field(description="Leave to here, part of the height.")] = 0,
    from_scale: Annotated[
        Scale, Field(description="Arrive at this size, 1 is its own.")
    ] = 1,
    to_scale: Annotated[
        Scale, Field(description="Leave at this size, 1 is its own.")
    ] = 1,
    from_turn: Annotated[
        Degrees, Field(description="Arrive turning from here, degrees clockwise.")
    ] = 0,
    to_turn: Annotated[
        Degrees, Field(description="Leave turning to here, degrees clockwise.")
    ] = 0,
    from_blur: Annotated[
        Blur, Field(description="Arrive from this blur, part of the height.")
    ] = 0,
    to_blur: Annotated[
        Blur, Field(description="Leave to this blur, part of the height.")
    ] = 0,
    ease: Annotated[
        Ease | OldEase,
        Field(
            description=f"How a piece arrives: {EASES_LISTED} It leaves with the "
            "mirror. The old none and power1 to power4 still work."
        ),
    ] = "cubic-out",
) -> str:
    """Words over the video, whole or as lines, words or letters that arrive and leave one by one."""
    settings = {**locals()}
    del settings["on"]
    _arrival_seconds(on, settings)
    shown = shown_frames(on)
    if not shown:
        return "null"
    covered = covered_frames(on)
    made = drawing.layer(
        layer_settings(settings, on),
        (on.width, on.height),
        on.fps,
        len(covered),
        on.cache,
    )
    return layer_over_shot(on, made, "text")
