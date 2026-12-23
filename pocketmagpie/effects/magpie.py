import math
from collections.abc import Sequence
from typing import Annotated, Literal

import numpy as np
from pydantic import AfterValidator, Field

from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    MotionFps,
    Use,
    colour_channels,
    covered_frames,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.layers import chase as drawing
from pocketmagpie.layers.chase_assets import assets
from pocketmagpie.layers.chase_motion import (
    View,
    bird_at,
    cat_at,
    dust_at,
    feather_at,
    shown_between,
    variation,
)
from pocketmagpie.presets import Presets
from pocketmagpie.state import UserError

NAME = "magpie"

Goes = Literal["right", "left"]
Follow = Literal["scene", "none"]


def shown_uses(uses: Sequence[Use], found: Presets) -> list[Use]:
    return [use for use in uses if not left_out(use, found)]


def left_out(use: Use, found: Presets) -> bool:
    return use.effect == NAME and not found.magpie.hidden_in_videos


def build_warnings(uses: Sequence[Use], found: Presets) -> list[str]:
    count = sum(use.effect == NAME for use in uses)
    warnings = []
    if count and not found.magpie.hidden_in_videos:
        warnings.append(
            "The chase won't show, because the magpie is off. Fix: pmag magpie --hide"
        )
    if count > 1:
        warnings.append(f"The cut has {count} chases: one is enough.")
    return warnings


def _known_chase(name: str) -> str:
    if name not in assets().chases:
        raise ValueError(f"there is no chase {name!r}. One of {', '.join(_chases())}")
    return name


def _chases() -> list[str]:
    return list(assets().chases)


def _scene(on: Canvas, follow: Follow) -> list[drawing.Affine]:
    covered = covered_frames(on)
    if follow == "none" or on.scenery is None:
        return [drawing.STILL] * len(covered)
    moved = on.scenery()
    found = []
    for frame in covered:
        a, b, c, d, e, f = (float(n) for n in np.round(moved(frame)[:2], 5).ravel())
        found.append((a, b, c, d, e, f))
    return found


def _view(on: Canvas, stage: drawing.Stage) -> View:
    x, y = stage.ground
    behind, ahead = x, on.width - x
    if stage.way < 0:
        behind, ahead = ahead, behind
    return View(
        -behind / stage.ppu,
        ahead / stage.ppu,
        -y / stage.ppu,
        (on.height - y) / stage.ppu,
    )


def _refuse_too_short(on: Canvas, needed: float) -> None:
    covered = covered_frames(on)
    if len(covered) / on.fps >= needed:
        return
    enough = math.ceil((needed + 1 / on.fps) * 10) / 10
    raise UserError(
        f"The chase takes longer than {on.end - on.start:g} s to leave the picture. "
        f"Fix: give it at least {enough:g} s, or raise pace"
    )


@effect(
    draws=True,
    version=2,
    examples=[
        {"size": 0.4, "pace": 2},
        {"chase": "over", "goes": "left", "size": 0.4, "pace": 2, "seed": 3},
        {"chase": "tease", "size": 0.4, "pace": 2, "light": "#8090c0"},
    ],
)
def magpie(
    on: Canvas,
    chase: Annotated[
        str,
        AfterValidator(_known_chase),
        Field(
            description="pounce: the cat leaps and the magpie darts up out of reach. "
            "over: the magpie turns back over the cat's head, and the cat skids round "
            "after it and leaves the way it came. tease: two swipes, and the magpie "
            "bobs out of reach each time.",
            json_schema_extra={"enum": _chases()},
        ),
    ] = "pounce",
    x: Annotated[
        float,
        Field(
            ge=-0.5,
            le=1.5,
            description="Where the gag happens, from the left edge, part of the width, "
            "on the picture at the effect's start.",
        ),
    ] = 0.5,
    y: Annotated[
        float,
        Field(
            ge=0,
            le=1.2,
            description="The ground the cat runs on, from the top edge, part of the "
            "height. Put it on ground, a wall or a ledge: the paws touch this line.",
        ),
    ] = 0.85,
    size: Annotated[
        float,
        Field(
            ge=0.03,
            le=0.4,
            description="The cat's length from nose to tail, part of the height.",
        ),
    ] = 0.13,
    goes: Annotated[
        Goes,
        Field(description="The way the chase runs in. left mirrors everything."),
    ] = "right",
    pace: Annotated[
        float,
        Field(
            ge=0.25,
            le=2,
            description="How fast the chase plays; 0.5 takes twice as long as 1. At 1 "
            "and the default size it takes about 1.5 s in an upright frame and 3 to "
            "4.5 s in a wide one.",
        ),
    ] = 1,
    seed: Annotated[
        int,
        Field(
            ge=0,
            le=2**32 - 1,
            description="Varies the stride, the wing beat, the smears, the dust and "
            "small heights and timings, so that two videos differ. The same settings "
            "give the same picture.",
        ),
    ] = 0,
    follow: Annotated[
        Follow,
        Field(
            description="scene: the ground moves with the picture, so the paws stay "
            "on it as the camera moves, and the effect stays inside one shot. none: "
            "it stays on the screen."
        ),
    ] = "scene",
    light: Annotated[
        Colour,
        Field(
            description="A colour that the cat and the magpie are multiplied by, to "
            "sit in a dark or tinted shot. white leaves their own colours."
        ),
    ] = "white",
    shadow: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="The flat shadows on the ground under them; 0 is none.",
        ),
    ] = 0.32,
    motion_fps: MotionFps = 0,
) -> str:
    """A flat cartoon cat chases a magpie across one shot, with smear frames, dust and a lost feather: they run in from outside the picture and leave it. It shows only while `pmag magpie --hide` is on."""
    if not shown_frames(on):
        return "null"
    found = assets()
    run = found.chases[chase]
    red, green, blue = colour_channels(light)
    stage = drawing.Stage(
        size * on.height / found.cat.length,
        (x * on.width, y * on.height),
        1 if goes == "right" else -1,
        shadow,
        (red, green, blue),
        seed,
    )
    varied = variation(seed)
    span = shown_between(run, pace, varied, _view(on, stage))
    if span is None:
        raise UserError("The chase never comes into the picture. Fix: move x or y")
    enters, leaves = span
    _refuse_too_short(on, (leaves - enters) / pace)
    covered = covered_frames(on)
    frames = []
    for held, scene in zip(
        held_frames(on, motion_fps), _scene(on, follow), strict=True
    ):
        at = enters + (held - covered.start) / on.fps * pace
        frames.append(
            drawing.Frame(
                cat_at(run, at, pace, varied),
                bird_at(run, at, pace, varied),
                dust_at(run, at),
                feather_at(run, at),
                scene,
            )
        )
    made = drawing.layer(stage, frames, (on.width, on.height), on.fps, on.cache)
    return layer_over_shot(on, made, NAME)
