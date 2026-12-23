import math
from collections.abc import Sequence
from typing import Annotated, Literal, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie import shape_follow
from pocketmagpie.effects.base import (
    Canvas,
    Colour,
    MotionFps,
    Patch,
    Use,
    coloured_on_reel,
    covered_frames,
    effect,
    held_frames,
    layer_over_shot,
    shown_frames,
)
from pocketmagpie.layers import magpie as drawing
from pocketmagpie.layers import magpie_motion as motion
from pocketmagpie.layers.magpie_assets import bird
from pocketmagpie.presets import Presets
from pocketmagpie.state import Seconds, UserError

NAME = "magpie"
HERE_LENGTHS = 1.5
HERE_LEAST_OF_HEIGHT = 0.1

Side = Literal["right", "left"]
Leaves = Literal["auto", "yes", "no"]
Follow = Literal["here", "scene", "none"]


def shown_uses(uses: Sequence[Use], found: Presets) -> list[Use]:
    return [use for use in uses if not left_out(use, found)]


def left_out(use: Use, found: Presets) -> bool:
    return use.effect == NAME and not found.magpie.hidden_in_videos


def build_warnings(uses: Sequence[Use], found: Presets) -> list[str]:
    count = sum(use.effect == NAME for use in uses)
    warnings = []
    if count and not found.magpie.hidden_in_videos:
        warnings.append(
            "The magpie won't show, because it is off. Fix: pmag magpie --hide"
        )
    if count > 1:
        warnings.append(f"The cut has {count} magpies: one is enough.")
    return warnings


class Flights(NamedTuple):
    perch: tuple[float, float]
    unit: float
    size: tuple[int, int]
    comes_from: Side
    leaves_to: Side

    def room(
        self, side: Side, perches: Sequence[tuple[float, float]] = ()
    ) -> motion.Room:
        width, height = self.size
        xs, ys = zip(*(perches or [self.perch]), strict=True)
        stand = bird().legs.stand
        across = max(xs) if side == "left" else width - min(xs)
        return motion.Room(
            across / self.unit,
            max(ys) / self.unit - stand,
            (height - min(ys)) / self.unit + stand,
        )

    def height_at(self, share: float | None) -> float | None:
        if share is None:
            return None
        return (self.perch[1] - share * self.size[1]) / self.unit - bird().legs.stand


def _refuse(
    seconds: Seconds, needed: Seconds, fps: float, what: str, then: str
) -> None:
    enough = math.ceil((needed + 1 / fps) * 10) / 10
    raise UserError(
        f"The magpie can't {what} in {seconds:g} s. "
        f"Fix: give it at least {enough:g} s{then}"
    )


def planned(
    flights: Flights,
    heights: tuple[float | None, float | None],
    leaves: Leaves,
    sits: motion.Sits,
    seed: int,
    seconds: Seconds,
    fps: float,
    perches: Sequence[tuple[float, float]] = (),
) -> motion.Plan:
    variation = motion.varied(seed)
    from_height, to_height = (flights.height_at(share) for share in heights)
    comes = motion.approach(flights.room(flights.comes_from), from_height, variation)
    goes = motion.departure(
        flights.room(flights.leaves_to, perches), to_height, variation
    )
    needed = motion.seconds_to_leave(comes, goes)
    if leaves == "yes" and seconds < needed:
        longest = motion.longest_to_leave(comes)
        _refuse(seconds, longest, fps, "land, sit and leave", ", or set leaves to auto")
    if seconds < motion.seconds_to_land(comes):
        _refuse(seconds, motion.seconds_to_land(comes), fps, "land", "")
    flies_out = leaves != "no" and seconds >= needed
    return motion.Plan(
        approach=comes,
        departure=goes if flies_out else None,
        leaves_at=motion.takeoff_time(comes, goes, seconds, variation)
        if flies_out
        else None,
        turns_back=flights.leaves_to == flights.comes_from,
        sits=sits,
        seed=seed,
        seconds=seconds,
    )


def _patch(on: Canvas, perch: tuple[float, float], length: float) -> Patch:
    half = max(HERE_LENGTHS * length, HERE_LEAST_OF_HEIGHT * on.height)
    x, y = perch
    return (x - half, y - half, x + half, y + half)


def _perch_moves(
    on: Canvas, follow: Follow, patch: Patch, perch: tuple[float, float]
) -> list[drawing.Shift]:
    covered = covered_frames(on)
    if follow == "none" or on.scenery is None:
        return [drawing.STILL] * len(covered)
    moved = on.scenery(patch if follow == "here" else None)
    found = []
    for frame in covered:
        [at] = shape_follow.moved(np.array([perch]), moved(frame))
        across, down = (round(float(n), 3) for n in at - perch)
        found.append((across, down))
    return found


@effect(
    draws=True,
    version=4,
    examples=[
        {"size": 0.3, "x": 0.7},
        {"size": 0.3, "x": 0.3, "comes_from": "left", "sits": "pecks", "seed": 3},
        {"size": 0.3, "x": 0.7, "follow": "none", "colour": "white"},
    ],
)
def magpie(
    on: Canvas,
    x: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="The perch, where its feet hold, from the left edge, part of "
            "the width, on the picture at the effect's start.",
        ),
    ] = 0.5,
    y: Annotated[
        float,
        Field(
            ge=0,
            le=1,
            description="The perch from the top edge, part of the height. Put it on "
            "the top of a rock, post, roof, railing or branch end.",
        ),
    ] = 0.7,
    size: Annotated[
        float,
        Field(
            ge=0.015,
            le=0.3,
            description="The bird from beak to tail tip, part of the height.",
        ),
    ] = 0.06,
    comes_from: Annotated[
        Side, Field(description="The edge it flies in from.")
    ] = "right",
    leaves_to: Annotated[
        Side | None,
        Field(
            description="The edge it flies out to. Unset: onward, the way it was "
            "facing."
        ),
    ] = None,
    from_y: Annotated[
        float | None,
        Field(
            ge=0,
            le=1,
            description="The height where it crosses the edge coming in, part of the "
            "height. Unset: a natural slope from above. Refused where the perch is "
            "too close to that edge.",
        ),
    ] = None,
    to_y: Annotated[
        float | None,
        Field(
            ge=0,
            le=1,
            description="The height where it crosses the edge going out. Unset: a "
            "natural climb, out of the top from a high perch. Set, it stays under the "
            "top edge until it crosses the side. Refused where the perch is too "
            "close to that edge.",
        ),
    ] = None,
    leaves: Annotated[
        Leaves,
        Field(
            description="auto: it flies out when there is time to land, sit for about "
            "0.7 s and leave the picture before the effect ends, which about 2.1 s "
            "always allows, and otherwise stays perched until the end. It touches "
            "down within 0.75 s of the start and is gone within 0.6 s of taking off. "
            "yes: it must leave. no: it stays."
        ),
    ] = "auto",
    sits: Annotated[
        motion.Sits,
        Field(
            description="looks: it looks around and flicks its tail. pecks: it pecks "
            "at the perch."
        ),
    ] = "looks",
    seed: Annotated[
        int,
        Field(
            ge=0,
            le=2**32 - 1,
            description="Varies the wing beat, glides, looks, flicks and small "
            "differences of path and timing, so that two videos differ. The same "
            "settings give the same picture.",
        ),
    ] = 0,
    follow: Annotated[
        Follow,
        Field(
            description="here: the perch moves with the picture around it, so the "
            "feet stay on it as the camera or a boat moves. scene: it moves with the "
            "whole picture. none: it stays on the screen. The bird moves with its "
            "perch and keeps its size and angle. With here or scene the effect stays "
            "inside one shot."
        ),
    ] = "here",
    colour: Annotated[
        Colour, Field(description="The one colour of the silhouette.")
    ] = "#0b0c0f",
    opacity: Annotated[
        float, Field(ge=0, le=1, description="0 is clear, 1 is solid.")
    ] = 0.965,
    soft: Annotated[
        float,
        Field(ge=0, le=0.01, description="Blur to match the shot, part of the height."),
    ] = 0.0004,
    motion_fps: MotionFps = 0,
) -> str:
    """One black magpie flies into a shot from outside the picture, lands on a perch, looks around and, if there is time, flies out. It shows only while `pmag magpie --hide` is on."""
    if not shown_frames(on):
        return "null"
    covered = covered_frames(on)
    perch = (x * on.width, y * on.height)
    length = size * on.height
    unit = length / drawing.beak_to_tail_tip_units()
    onward: Side = "left" if comes_from == "right" else "right"
    flights = Flights(
        perch, unit, (on.width, on.height), comes_from, leaves_to or onward
    )
    moves = _perch_moves(on, follow, _patch(on, perch, length), perch)
    plan = planned(
        flights,
        (from_y, to_y),
        leaves,
        sits,
        seed,
        len(covered) / on.fps,
        on.fps,
        [(perch[0] + across, perch[1] + down) for across, down in moves],
    )
    frames = [
        drawing.Frame(
            drawing.shutter_poses(plan, (held - covered.start) / on.fps), moved
        )
        for held, moved in zip(held_frames(on, motion_fps), moves, strict=True)
    ]
    made = drawing.layer(
        drawing.Place(perch, unit, comes_from == "right"),
        drawing.Look(soft * on.height, opacity),
        frames,
        (on.width, on.height),
        on.fps,
        on.cache,
    )
    return layer_over_shot(on, made, NAME, coloured_on_reel(colour, on.fps))
