import json
import re
from functools import cache
from importlib.resources import files
from itertools import pairwise
from typing import Annotated, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

PATH_TOKEN = re.compile(r"[A-Za-z]|-?\d+(?:\.\d+)?")
NUMBERS_AFTER = {"M": 2, "L": 2, "Q": 4, "C": 6, "Z": 0}

DownPoint = tuple[float, float]
Key = tuple[float, float]


def path_commands(path: str) -> list[tuple[str, list[float]]]:
    tokens = PATH_TOKEN.findall(path)
    found: list[tuple[str, list[float]]] = []
    at = 0
    while at < len(tokens):
        command = tokens[at]
        if command not in NUMBERS_AFTER:
            raise ValueError(f"a shape's path has {command!r} where a command goes")
        count = NUMBERS_AFTER[command]
        numbers = [float(token) for token in tokens[at + 1 : at + 1 + count]]
        if len(numbers) != count:
            raise ValueError(f"{command} in a shape's path needs {count} numbers")
        found.append((command, numbers))
        at += 1 + count
    if not found or found[0][0] != "M":
        raise ValueError("a shape's path starts with M")
    return found


def _readable(path: str) -> str:
    path_commands(path)
    return path


def _in_time_order(track: tuple[Key, ...]) -> tuple[Key, ...]:
    if not track or any(after[0] <= before[0] for before, after in pairwise(track)):
        raise ValueError("the keys of a track need times that go up")
    return track


Track = Annotated[tuple[Key, ...], AfterValidator(_in_time_order)]


class Asset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Shape(Asset):
    colour: str
    path: Annotated[str, AfterValidator(_readable)]


class Pose(Asset):
    hip: DownPoint
    shoulder: DownPoint
    arch: float
    head: DownPoint
    fore_near: DownPoint
    fore_far: DownPoint
    hind_near: DownPoint
    hind_far: DownPoint


class Cat(Asset):
    length: float = Field(gt=0)
    stride: float = Field(gt=0)
    gallop: tuple[str, ...] = Field(min_length=4)
    poses: dict[str, Pose]
    far_ear: tuple[Shape, ...]
    head: tuple[Shape, ...]
    ear: tuple[Shape, ...]
    muzzle: tuple[Shape, ...]
    eye: tuple[Shape, ...]
    nose: tuple[Shape, ...]
    stripe: Shape


class Magpie(Asset):
    size: float = Field(gt=0)
    lean: float
    belly: Shape
    wing: Shape
    white: Shape
    blue: Shape
    eye: Shape


class Wag(Asset):
    degrees: float
    speed: float


class Mover(Asset):
    x: Track
    height: Track
    turn: Track
    stretch: Track
    smear: Track
    facing: Track


class CatTracks(Mover):
    tilt: Track
    poses: dict[str, Track]
    wag: Wag


class BirdTracks(Mover):
    beats: float


class Dust(Asset):
    at: float
    x: float
    strength: float


class Feather(Asset):
    at: float
    x: float
    height: float


class Chase(Asset):
    cat: CatTracks
    bird: BirdTracks
    dust: tuple[Dust, ...]
    feather: Feather

    @model_validator(mode="after")
    def _both_leave(self) -> Self:
        for name, mover in (("cat", self.cat), ("bird", self.bird)):
            ends = mover.x[:2], mover.x[-2:]
            if any(len(end) < 2 or end[0][1] == end[1][1] for end in ends):
                raise ValueError(f"the {name} has to be moving at its first and last x")
        return self


class Assets(Asset):
    colours: dict[str, Annotated[str, Field(pattern="^#[0-9a-f]{6}$")]]
    cat: Cat
    magpie: Magpie
    feather: tuple[Shape, ...]
    chases: dict[str, Chase]

    @model_validator(mode="after")
    def _everything_named_is_there(self) -> Self:
        poses = set(self.cat.poses)
        named = set(self.cat.gallop)
        for chase in self.chases.values():
            named |= set(chase.cat.poses)
        if missing := sorted(named - poses):
            raise ValueError(f"there is no pose named {', '.join(missing)}")
        cat, bird = self.cat, self.magpie
        shapes = [*cat.far_ear, *cat.head, *cat.ear, *cat.muzzle, *cat.eye]
        shapes += [
            *cat.nose,
            cat.stripe,
            bird.belly,
            bird.wing,
            bird.white,
            bird.blue,
            bird.eye,
        ]
        shapes += self.feather
        used = {shape.colour for shape in shapes} | {"orange", "deep", "cream", "ink"}
        if unknown := sorted(used - set(self.colours)):
            raise ValueError(f"there is no colour named {', '.join(unknown)}")
        return self


@cache
def assets() -> Assets:
    text = files("pocketmagpie").joinpath("chase.json").read_text()
    return Assets.model_validate(json.loads(text))
