import json
from functools import cache
from importlib.resources import files
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Length = Annotated[float, Field(gt=0)]
Spread = Annotated[float, Field(ge=0)]
Point = tuple[float, float]
Point3 = tuple[float, float, float]
Ball = tuple[float, float, Length]
FEATHERS = 6
WING_POINTS_BESIDES_FEATHER_TIPS = 5
TAIL_SEGMENTS = 5
Thicknesses = tuple[Length, Length, Length, Length, Length, Length]
Fanned = tuple[Spread, Spread, Spread, Spread, Spread, Spread]


class Asset(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Head(Asset):
    neck_base: Point
    reach: Length
    stretch: Spread
    radius: Length
    beak: Annotated[tuple[Point, ...], Field(min_length=3)]


class Wing(Asset):
    shoulder: Point3
    arm: Length
    longest_feather: Length
    shortest_feather: Length
    back: Length
    folded: Annotated[
        tuple[Point3, ...],
        Field(
            min_length=FEATHERS + WING_POINTS_BESIDES_FEATHER_TIPS,
            max_length=FEATHERS + WING_POINTS_BESIDES_FEATHER_TIPS,
        ),
    ]


class Tail(Asset):
    root: Point
    segment: Length
    depth: Thicknesses
    depth_fanned: Fanned
    width: Thicknesses
    width_fanned: Fanned


class Legs(Asset):
    hip: Point3
    stand: Length
    apart: Spread
    dangle: Point
    thickness: tuple[Length, Length, Length]
    toe_back: Spread
    toe_front: Spread
    toe_thickness: tuple[Length, Length]


class Bird(Asset):
    body: Annotated[tuple[Ball, ...], Field(min_length=2)]
    head: Head
    wing: Wing
    tail: Tail
    legs: Legs


@cache
def bird() -> Bird:
    text = files("pocketmagpie").joinpath("magpie.json").read_text()
    return Bird.model_validate(json.loads(text))
