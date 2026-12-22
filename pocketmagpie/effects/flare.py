import random
from typing import Annotated, NamedTuple

from pydantic import Field

from pocketmagpie.effects.base import (
    KEYED_COLOUR_HELP,
    Canvas,
    ColourKey,
    KeyedColour,
    KeyedFraction,
    covered_frames,
    effect,
    enabled_on,
    just_before_each_frame,
    on_reel_time,
    over_the_shot,
    shown_frames,
)
from pocketmagpie.keys import FIRST_FREE_REGISTER, UNIT, Key, Keyed, expression
from pocketmagpie.layers.light import Plane, channel_shares, is_zero, working_plane

POINT = Keyed(-0.5, 1.5)
SIZE = Keyed(0.05, 1)
MOST_GHOSTS = 8
ROWS = 270
LIGHT_X, LIGHT_Y, REACH, STRENGTH, STREAK, RING, ACROSS, DOWN = range(
    FIRST_FREE_REGISTER, FIRST_FREE_REGISTER + 8
)
CHANNEL_RING_RADII = (1.05, 1, 0.95)
CORE_WHITENESS = 0.75
Moving = float | list[Key]


class Ghost(NamedTuple):
    past_the_centre: float
    radius_per_size: float
    brightness: float
    hollow: bool
    channels: tuple[float, float, float]


def _ghosts(count: int, seed: int) -> list[Ghost]:
    chance = random.Random(seed)
    return [
        Ghost(
            past_the_centre=0.2 + (number + chance.random()) * 1.6 / count,
            radius_per_size=chance.uniform(0.1, 0.65),
            brightness=chance.uniform(0.12, 0.3),
            hollow=chance.random() < 0.35,
            channels=(
                chance.uniform(0.5, 1),
                chance.uniform(0.6, 1),
                chance.uniform(0.6, 1),
            ),
        )
        for number in range(count)
    ]


def _ghost_light(ghost: Ghost, channel: int, centre_x: float) -> str:
    place_x = (
        f"{centre_x:.6f}+({centre_x:.6f}-ld({LIGHT_X}))*{ghost.past_the_centre:.6f}"
    )
    place_y = f"0.5+(0.5-ld({LIGHT_Y}))*{ghost.past_the_centre:.6f}"
    away = (
        f"hypot(ld({ACROSS})-({place_x}),ld({DOWN})-({place_y}))"
        f"/(ld({REACH})*{ghost.radius_per_size:.6f})"
    )
    shape = (
        f"exp(-pow(({away}-0.9)/0.08,2))"
        if ghost.hollow
        else f"clip((1-{away})/0.12,0,1)*(0.5+0.5*min(1,pow({away},3)))"
    )
    return f"{ghost.brightness * ghost.channels[channel]:.6f}*{shape}"


def _light(channel: int, share: str, ghosts: list[Ghost], centre_x: float) -> str:
    from_x = f"(ld({ACROSS})-ld({LIGHT_X}))"
    from_y = f"(ld({DOWN})-ld({LIGHT_Y}))"
    away = f"hypot({from_x},{from_y})"
    core = (
        f"exp(-pow({away}/(0.09*ld({REACH})),2))*({share}+(1-{share})*{CORE_WHITENESS})"
    )
    halo = f"0.55*pow(max(0,1-{away}/(1.6*ld({REACH}))),3)*{share}"
    thickness = f"max(0.004,0.012*ld({REACH}))"
    streak = (
        f"ld({STREAK})*{share}*pow(max(0,1-abs({from_x})/(5*ld({REACH}))),2)"
        f"*(exp(-pow({from_y}/{thickness},2))+0.25*exp(-pow({from_y}/(4*{thickness}),2)))"
    )
    ring = (
        f"0.6*ld({RING})*{share}*exp(-pow(({away}-{CHANNEL_RING_RADII[channel]}"
        f"*0.8*ld({REACH}))/(0.03*ld({REACH})+0.003),2))"
    )
    ghosted = "".join(
        f"+{_ghost_light(ghost, channel, centre_x)}*{share}" for ghost in ghosts
    )
    # ffmpeg's geq wraps values over 255 round to dark instead of clipping them
    return f"min(255,255*ld({STRENGTH})*({core}+{halo}+{streak}+{ring}{ghosted}))"


def _plane_light(
    on: Canvas,
    plane: Plane,
    keyed: dict[str, tuple[Moving, Keyed]],
    colour: str | list[ColourKey],
    ghosts: list[Ghost],
) -> str:
    value = {
        name: expression(keys, on.fps, bounds, variable="T")
        for name, (keys, bounds) in keyed.items()
    }
    aspect = on.width / on.height
    stored = (
        f"st({LIGHT_X},({value['x']})*{aspect:.6f});st({LIGHT_Y},{value['y']})"
        f";st({REACH},{value['size']});st({STRENGTH},{value['strength']})"
        f";st({STREAK},{value['streak']});st({RING},{value['ring']})"
        f";st({ACROSS},(X+0.5)/{plane.width}*{aspect:.6f})"
        f";st({DOWN},(Y+0.5)/{plane.height})"
    )
    return ":".join(
        f"{name}='{stored};{_light(channel, f'({share})', ghosts, aspect / 2)}'"
        for channel, (name, share) in enumerate(
            zip("rgb", channel_shares(colour, on.fps), strict=True)
        )
    )


@effect(
    examples=[
        {"x": 0.25, "y": 0.3, "strength": 0.9, "size": 0.4},
        {
            "x": [{"at": 0.34, "value": -0.2}, {"at": 0.6, "value": 1.2}],
            "y": 0.35,
            "colour": "#9fc8ff",
            "streak": 0.9,
            "ghosts": 6,
            "seed": 4,
        },
    ]
)
def flare(
    on: Canvas,
    x: Annotated[
        Moving,
        POINT,
        Field(description="The light, from the left edge, part of the width."),
    ] = 0.25,
    y: Annotated[
        Moving,
        POINT,
        Field(description="The light, from the top edge, part of the height."),
    ] = 0.25,
    strength: Annotated[
        KeyedFraction, Field(description="0 is none, 1 is full.")
    ] = 0.8,
    size: Annotated[
        float | list[Key],
        SIZE,
        Field(description="Reach of the light, as a part of the frame's height."),
    ] = 0.3,
    colour: Annotated[KeyedColour, Field(description=KEYED_COLOUR_HELP)] = "#ffd9a0",
    ghosts: Annotated[
        int,
        Field(
            ge=0,
            le=MOST_GHOSTS,
            description="Soft discs and rings on the line from the light through "
            "the frame's centre.",
        ),
    ] = 4,
    streak: Annotated[
        KeyedFraction, Field(description="A level line of light through the light.")
    ] = 0.4,
    ring: Annotated[
        KeyedFraction, Field(description="A ring of light round the light.")
    ] = 0.3,
    seed: Annotated[
        int, Field(ge=0, description="The same seed, the same ghosts.")
    ] = 0,
) -> str:
    """A lens flare: a light with a line through it, a ring and ghosts, screened over the video."""
    shown = shown_frames(on)
    if not shown or is_zero(strength):
        return "null"
    plane = working_plane(on, ROWS)
    keyed = {
        "x": (x, POINT),
        "y": (y, POINT),
        "size": (size, SIZE),
        "strength": (strength, UNIT),
        "streak": (streak, UNIT),
        "ring": (ring, UNIT),
    }
    drawn = (
        f"color=c=black:s={plane.width}x{plane.height}:r={on.fps},format=gbrp"
        f",{on_reel_time(on, shown)}"
        f",geq={_plane_light(on, plane, keyed, colour, _ghosts(ghosts, seed))}"
        f",scale={on.width}:{on.height}:flags=bilinear"
        f",{just_before_each_frame(on)}"
    )
    mix = f"blend=all_mode=screen:shortest=1:eof_action=pass:{enabled_on(covered_frames(on), on.fps)}"
    return over_the_shot(drawn, "flare", mix)
