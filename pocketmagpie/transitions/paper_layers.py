from typing import Annotated

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.effects.base import (
    Colour,
    Fraction,
    RimColour,
    RimWidth,
    TornDepth,
    TornDetail,
    blue_green_red,
)
from pocketmagpie.layers import paper as drawing
from pocketmagpie.layers import paper_layers as piled
from pocketmagpie.layers.planes import in_step
from pocketmagpie.order import Seed
from pocketmagpie.transitions.base import Window, in_whole_frames, transition

MOST_SHEETS = 5


@transition(
    examples=[
        {},
        {"shape": "star", "pile": "behind", "size": 0.22, "x": 0.55, "y": 0.5},
        {
            "colours": ["#c4422e"],
            "shape": "circle",
            "x": 0,
            "y": 0,
            "crumple": 0,
            "motion_fps": 0,
        },
    ],
    length=1.6,
)
def paper_layers(
    on: Window,
    colours: Annotated[
        list[Colour],
        Field(
            min_length=1,
            max_length=MOST_SHEETS,
            description="One sheet for each colour, in the order in which they pop up.",
        ),
    ] = ["#2a2a2c", "#cb964e", "#e8e0ce"],  # noqa: B006
    shape: Annotated[
        piled.Shape, Field(description="The shape of the sheets and of the opening.")
    ] = "ragged",
    x: Annotated[
        Fraction,
        Field(description="The point they grow round, from the left, part of width."),
    ] = 0.5,
    y: Annotated[
        Fraction,
        Field(description="The point they grow round, from the top, part of height."),
    ] = 0.45,
    size: Annotated[
        float,
        Field(
            gt=0,
            le=1,
            description="How far the first sheet reaches from the point, as a part of "
            "the frame's height.",
        ),
    ] = 0.36,
    pile: Annotated[
        piled.Pile,
        Field(
            description="over: each later sheet is smaller and lies on top. behind: "
            "each later sheet is larger and lies under the ones before."
        ),
    ] = "over",
    turn: Annotated[
        float,
        Field(
            ge=-90,
            le=90,
            description="Degrees each later sheet, and then the opening, is turned "
            "from the one before, clockwise.",
        ),
    ] = 14,
    fills: Annotated[
        bool,
        Field(
            description="The last sheet grows on after it pops until it covers the "
            "whole frame, before the opening. false leaves it at its size."
        ),
    ] = True,
    crumple: Annotated[
        Fraction, Field(description="How crumpled the sheets are. 0 is smooth.")
    ] = 0.7,
    rough: TornDepth = 0.5,
    detail: TornDetail = 0.7,
    rim: RimWidth = 0.008,
    rim_colour: RimColour = "white",
    shadow: Annotated[
        Fraction, Field(description="How dark the soft shadow of each sheet is.")
    ] = 0.6,
    seed: Seed = 0,
    motion_fps: Annotated[
        int,
        Field(
            ge=0,
            le=60,
            description="Pictures a second that the paper moves in, each held until "
            "the next: held steps are what makes it look like paper. 0 is smooth.",
        ),
    ] = 10,
) -> str:
    """Torn sheets of coloured paper pop up one after another round a point, then an opening torn in them shows the next shot and grows until it fills the frame. Place it with align."""
    stack = piled.Stack(
        drawing.Rip(on.height, rough, detail, rim, seed),
        tuple(map(blue_green_red, colours)),
        blue_green_red(rim_colour),
        shape,
        (x * on.width, y * on.height),
        size,
        pile,
        turn,
        fills,
        crumple,
        shadow,
    )
    made = piled.layers(
        stack, (on.width, on.height), on.frames, on.fps, motion_fps, on.cache
    )
    return ";".join(
        [
            f"[a]{in_step(on)}[paper_before]",
            f"[b]{in_step(on)}[paper_next]",
            f"{colour.movie_filter(made.mask)},format=gbrp,{in_step(on)}[paper_mask]",
            f"{colour.movie_filter(made.cover)},format=gbrap,{in_step(on)}[paper_cover]",
            "[paper_before][paper_next][paper_mask]maskedmerge[paper_opened]",
            f"[paper_opened][paper_cover]overlay=format=gbrp,{in_whole_frames(on.fps)}",
        ]
    )
