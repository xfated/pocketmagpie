import math
from typing import Annotated

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    KeyedColour,
    KeyedFraction,
    Moving,
    effect,
    shown_frames,
)
from pocketmagpie.keys import Keyed, on_frames
from pocketmagpie.layers.light import (
    Plane,
    commanded,
    highlights,
    screened_over_shot,
    working_plane,
)

SIZE = Keyed(0.002, 1)
ROUND_ROWS = 540
STREAK_ROWS = 360
MOST_PASSES = 10
LEFT_AT_THE_END_OF_A_STREAK = 0.1
PASSES_REACH_PAST_THE_SIZE = 1.5
CORE_SIGMA = 0.004
NEAR_SHARE_OF_REACH = 0.25


def _round_glow(
    on: Canvas, shown: range, plane: Plane, size: Moving, commands: list[str]
) -> str:
    size_on = on_frames(size, on.fps, SIZE)

    def blur(part: str, share_of_reach: float) -> str:
        def sigmas(frame: int) -> dict[str, float]:
            sigma = size_on(frame) * plane.height / 2 * share_of_reach
            return {"sigma": sigma, "sigmaV": sigma}

        moves = isinstance(size, list)
        return commanded(on, shown, "gblur", part, sigmas, moves, commands) + ":steps=2"

    label = f"{on.instance}_round"
    return (
        f",split[{label}_far][{label}_near]"
        f";[{label}_far]{blur('far', 1)}[{label}_wide]"
        f";[{label}_near]{blur('near', NEAR_SHARE_OF_REACH)}[{label}_tight]"
        f";[{label}_wide][{label}_tight]blend=all_mode=average"
    )


def _longest(size: Moving) -> float:
    return max(key.value for key in size) if isinstance(size, list) else size


def _doubling_passes(longest: float) -> int:
    return min(MOST_PASSES, max(1, math.ceil(math.log2(longest + 1))))


def _smear_pass(
    on: Canvas,
    shown: range,
    name: str,
    step: int,
    size: Moving,
    rows: int,
    commands: list[str],
) -> str:
    size_on = on_frames(size, on.fps, SIZE)

    def fades(frame: int) -> dict[str, float]:
        kept = LEFT_AT_THE_END_OF_A_STREAK ** (step / (size_on(frame) * rows))
        return {"romax": kept, "gomax": kept, "bomax": kept}

    def fade(side: str) -> str:
        return commanded(
            on,
            shown,
            "colorlevels",
            f"{name}_{side}",
            fades,
            isinstance(size, list),
            commands,
        )

    label = f"{on.instance}_{name}"
    return (
        f",split=3[{label}_c][{label}_r][{label}_l];"
        f"[{label}_r]pad=iw+{step}:ih:{step}:0,crop=iw-{step}:ih:0:0,{fade('r')}[{label}_rz];"
        f"[{label}_l]crop=iw-{step}:ih:{step}:0,pad=iw+{step}:ih:0:0,{fade('l')}[{label}_lz];"
        f"[{label}_c][{label}_rz]blend=all_mode=lighten[{label}_cr];"
        f"[{label}_cr][{label}_lz]blend=all_mode=lighten"
    )


def _line(
    on: Canvas,
    shown: range,
    plane: Plane,
    number: int,
    degrees: float,
    size: Moving,
    commands: list[str],
) -> str:
    turn = math.radians(degrees)
    level = degrees % 180 == 0
    side = math.ceil(math.hypot(*plane) / 2) * 2
    across = plane.width if level else side
    longest = _longest(size) * plane.height * PASSES_REACH_PAST_THE_SIZE
    smears = "".join(
        _smear_pass(on, shown, f"line{number}_{p}", 2**p, size, plane.height, commands)
        for p in range(_doubling_passes(longest))
        if 2**p < across
    )
    if level:
        return smears.removeprefix(",")
    return (
        f"format=gbrp,rotate=a={-turn:.6f}:ow={side}:oh={side},format=gbrp16le"
        f"{smears},format=gbrp"
        f",rotate=a={turn:.6f}:ow={plane.width}:oh={plane.height},format=gbrp16le"
    )


def _streaked(
    on: Canvas,
    shown: range,
    plane: Plane,
    streaks: int,
    angle: float,
    size: Moving,
    commands: list[str],
) -> str:
    label = f"{on.instance}_streaks"
    lines = [f"{label}_{n}" for n in range(streaks)]
    copies = "".join(f"[{line}]" for line in lines)
    drawn = "".join(
        f";[{line}]{_line(on, shown, plane, n, angle + n * 180 / streaks, size, commands)}[{line}z]"
        for n, line in enumerate(lines)
    )
    joined = "".join(
        f";[{label}_sum{n}][{line}z]blend=all_mode=lighten[{label}_sum{n + 1}]"
        for n, line in enumerate(lines)
    )
    return (
        f",split={streaks + 1}[{label}_core]{copies}"
        f";[{label}_core]gblur=sigma={CORE_SIGMA * plane.height:.6f}[{label}_sum0]"
        f"{drawn}{joined};[{label}_sum{streaks}]null"
    )


def _less_its_source(on: Canvas, spread: str) -> str:
    name = f"{on.instance}_outside"
    return (
        f",split[{name}_source][{name}_in];[{name}_in]null{spread}[{name}_spread];"
        f"[{name}_spread][{name}_source]blend=all_mode=subtract"
    )


@effect(
    examples=[
        {
            "threshold": 0.4,
            "strength": 1,
            "size": 0.05,
            "colour": "#ff3a10",
            "tint": 1,
        },
        {"threshold": 0.6, "strength": 0.8, "size": 0.3, "streaks": 2, "angle": 45},
        {
            "threshold": 0.5,
            "streaks": 1,
            "size": [{"at": 0.34, "value": 0.1}, {"at": 0.6, "value": 0.5}],
            "colour": "#4a90ff",
            "tint": 0.8,
        },
    ]
)
def glow(
    on: Canvas,
    strength: Annotated[
        KeyedFraction, Field(description="How strong the added light is. 0 is none.")
    ] = 0.5,
    threshold: Annotated[
        KeyedFraction,
        Field(description="Only parts brighter than this glow, from their luma."),
    ] = 0.7,
    size: Annotated[
        Moving,
        SIZE,
        Field(
            description="How far the light reaches, as a part of the frame's height. "
            "A round glow is usually up to 0.3; streaks can take 1."
        ),
    ] = 0.03,
    colour: Annotated[
        KeyedColour, Field(description=f"The tint of the light: {KEYED_COLOUR_HELP}")
    ] = "white",
    tint: Annotated[
        KeyedFraction,
        Field(description="0 keeps the light's own colour, 1 is all colour."),
    ] = 0,
    streaks: Annotated[
        int,
        Field(
            ge=0,
            le=3,
            description="0 is a round glow; 1 a line both ways, 2 a cross, 3 a "
            "six-point star.",
        ),
    ] = 0,
    angle: Annotated[
        float,
        Field(
            ge=-360,
            le=360,
            description="Turn of the streaks, degrees clockwise from level.",
        ),
    ] = 0,
    outside: Annotated[
        bool,
        Field(
            description="The light falls only round the bright parts, not on them, so "
            "snow, clouds and lamps keep their own colour."
        ),
    ] = False,
) -> str:
    """Spread light from the bright parts of the shot over what is round them, as a glow or as streaks."""
    shown = shown_frames(on)
    if not shown or strength == 0:
        return "null"
    commands: list[str] = []
    plane = working_plane(on, STREAK_ROWS if streaks else ROUND_ROWS)
    light = highlights(
        on,
        shown,
        plane,
        threshold=threshold,
        colour=colour,
        tint=tint,
        strength=strength,
        commands=commands,
    )
    spread = (
        _streaked(on, shown, plane, streaks, angle, size, commands)
        if streaks
        else _round_glow(on, shown, plane, size, commands)
    )
    light += _less_its_source(on, spread) if outside else spread
    return screened_over_shot(on, light, commands)
