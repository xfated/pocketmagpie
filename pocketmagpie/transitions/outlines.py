from typing import Annotated

import numpy as np
from pydantic import Field

from pocketmagpie.effects.base import Colour, Fraction, flat_colour
from pocketmagpie.layers import smooth
from pocketmagpie.layers.noise import DEEPEST
from pocketmagpie.layers.planes import (
    Grid,
    Plane,
    Wanted,
    in_step,
    planes,
    progress,
)
from pocketmagpie.transitions.base import Window, in_whole_frames, transition

# Picked by eye on 720x1280 travel footage, until the outlines read as light on black.
LINE_SOFTNESS = 0.0012
AROUND_A_LINE = 0.0375
COLOUR_SOFTNESS = 0.0024
CLOSE_GLOW, WIDE_GLOW = 0.0078, 0.031
GLOW_SHRINK = 4
SATURATED = 2.4
LEFT_OF_THE_SHOT = 0.05
FADED_AFTER, TURNS_FROM, TURNS_UNTIL, RETURNS_FROM = 0.28, 0.38, 0.62, 0.68
WAVE_LAG = 0.9
WAVE_EDGE_SWAY = 0.05


def _more_colour() -> str:
    others = (1 - SATURATED) / 3
    own = others + SATURATED
    mix = ":".join(
        f"{to}{of}={own if to == of else others:.4f}" for to in "rgb" for of in "rgb"
    )
    return f"colorchannelmixer={mix}"


def _brightest(taken: str, made: str) -> list[str]:
    parts = "".join(f"[{made}_{plane}]" for plane in "gbr")
    return [
        f"[{taken}]extractplanes=g+b+r{parts}",
        f"[{made}_g][{made}_b]lut2='max(x,y)'[{made}_gb]",
        f"[{made}_gb][{made}_r]lut2='max(x,y)'[{made}]",
    ]


def _bright_colours(shot: str, on: Window) -> list[str]:
    return [
        (
            f"[{shot}_colours]gblur=sigma={COLOUR_SOFTNESS * on.height:.3f},"
            f"{_more_colour()},split=2[{shot}_rich][{shot}_to_part]"
        ),
        *_brightest(f"{shot}_to_part", f"{shot}_top"),
        f"[{shot}_top]format=gray,format=gbrp[{shot}_tops]",
        (
            f"[{shot}_rich][{shot}_tops]"
            f"{_on_each_plane('clip(x*255/(y+1)+25,0,255)')}[{shot}_bright]"
        ),
    ]


def _on_each_plane(expression: str) -> str:
    return "lut2=" + ":".join(f"c{plane}='{expression}'" for plane in range(3))


def _blurred(part: float, on: Window) -> str:
    small = f"scale={on.width // GLOW_SHRINK}:{on.height // GLOW_SHRINK}:flags=area"
    sigma = max(0.1, part * on.height / GLOW_SHRINK)
    return (
        f"{small},gblur=sigma={sigma:.3f},scale={on.width}:{on.height}:flags=bilinear"
    )


def _lines(shot: str, on: Window, detail: float) -> list[str]:
    softness = max(0.4, LINE_SOFTNESS * on.height)
    stands_out, soft = 1.7 - 1.1 * detail, max(1, 62 - 72 * detail)
    return [
        (
            f"[{shot}_edges]gblur=sigma={softness:.3f},"
            f"sobel=scale={softness:.4f}[{shot}_steep]"
        ),
        *_brightest(f"{shot}_steep", f"{shot}_edge"),
        f"[{shot}_edge]split=2[{shot}_sharp][{shot}_wide]",
        f"[{shot}_wide]{_blurred(AROUND_A_LINE, on)}[{shot}_around]",
        (
            f"[{shot}_sharp][{shot}_around]lut2="
            f"'clip((x-{stands_out:.3f}*y)/(1.8*y+{soft:.1f})*255,0,255)',"
            f"format=gray,format=gbrp[{shot}_lines]"
        ),
    ]


def _with_bloom(shot: str, on: Window) -> list[str]:
    return [
        (
            f"[{shot}_bright][{shot}_lines]blend=all_mode=multiply,"
            f"split=3[{shot}_lit][{shot}_to_close][{shot}_to_far]"
        ),
        f"[{shot}_to_close]{_blurred(CLOSE_GLOW, on)}[{shot}_close]",
        f"[{shot}_to_far]{_blurred(WIDE_GLOW, on)}[{shot}_far]",
        f"[{shot}_lit][{shot}_close]blend=all_mode=addition[{shot}_near]",
        f"[{shot}_near][{shot}_far]blend=all_mode=addition,format=gbrp[{shot}_glow]",
    ]


def _glowing(shot: str, on: Window, colour: str | None, detail: float) -> list[str]:
    colours = (
        _bright_colours(shot, on)
        if colour is None
        else [f"[{shot}_colours]{flat_colour(colour)}[{shot}_bright]"]
    )
    return [*_lines(shot, on, detail), *colours, *_with_bloom(shot, on)]


@transition(
    examples=[
        {},
        {"x": 0, "y": 1, "colour": "#40e0ff"},
        {"detail": 1, "glow": 0.5},
    ],
    length=1.3,
)
def outlines(
    on: Window,
    x: Annotated[
        Fraction,
        Field(description="Where the change starts, from the left. Best on a subject."),
    ] = 0.5,
    y: Annotated[
        Fraction, Field(description="Where the change starts, from the top.")
    ] = 0.5,
    glow: Annotated[
        Fraction, Field(description="How bright the glowing outlines are.")
    ] = 1,
    detail: Annotated[
        Fraction,
        Field(
            description="How many faint edges light up too: 0 draws only the strongest "
            "outlines, 1 also draws fine texture."
        ),
    ] = 0.5,
    colour: Annotated[
        Colour | None,
        Field(
            description="One colour for all the outlines. Left out: the shot's own "
            "colours, made stronger."
        ),
    ] = None,
) -> str:
    """A wave spreads from a point and turns the shot dark, leaving only its glowing outlines. They turn into the outlines of the next shot, which then fills in with the same wave. Place it with align."""
    furthest = np.hypot(max(x, 1 - x) * on.width / on.height, max(y, 1 - y))

    def levels(grid: Grid, frame: int) -> list[Plane]:
        at = progress(on, frame)
        across, down = grid.x / on.height, grid.y / on.height
        uneven = np.sin(7 * across + 2) * np.sin(5 * down + 1)
        away = np.hypot(across - x * on.width / on.height, down - y) / furthest
        lag = np.clip(
            away * (1 - WAVE_EDGE_SWAY) + WAVE_EDGE_SWAY * (uneven + 1) / 2, 0, 1
        )
        passed = at * (1 + WAVE_LAG) - lag * WAVE_LAG
        faded = smooth(0, FADED_AFTER, passed)
        turned = smooth(TURNS_FROM, TURNS_UNTIL, passed)
        returned = smooth(RETURNS_FROM, 1, passed)
        dark = np.minimum(faded, 1 - returned)
        shares = (
            (1 - faded) ** 1.5 + LEFT_OF_THE_SHOT * dark * (1 - turned),
            returned**1.5 + LEFT_OF_THE_SHOT * dark * turned,
            glow * dark * (1 - turned),
            glow * dark * turned,
        )
        return [share * DEEPEST for share in shares]

    names = ("a_share", "b_share", "a_glow_share", "b_glow_share")
    made_from = [x, y, glow]
    return ";".join(
        [
            *(
                f"[{shot}]{in_step(on)},split=3[{shot}_plain][{shot}_edges][{shot}_colours]"
                for shot in "ab"
            ),
            *planes(
                on, "outlines", made_from, [Wanted(name) for name in names], levels
            ),
            *_glowing("a", on, colour, detail),
            *_glowing("b", on, colour, detail),
            "[a_plain][a_share]blend=all_mode=multiply:shortest=1[a_left]",
            "[b_plain][b_share]blend=all_mode=multiply:shortest=1[b_left]",
            "[a_glow][a_glow_share]blend=all_mode=multiply:shortest=1[a_light]",
            "[b_glow][b_glow_share]blend=all_mode=multiply:shortest=1[b_light]",
            "[a_left][b_left]blend=all_mode=addition[shots]",
            "[a_light][b_light]blend=all_mode=addition[lights]",
            "[shots][lights]blend=all_mode=screen,format=gbrp,"
            + in_whole_frames(on.fps),
        ]
    )
