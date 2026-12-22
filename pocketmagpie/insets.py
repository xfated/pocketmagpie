from collections.abc import Iterable
from itertools import pairwise
from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import timing
from pocketmagpie.colour import Gamma, Grade
from pocketmagpie.effects.base import Blend, Colour, Fraction, Mask
from pocketmagpie.framing import Box as Subject
from pocketmagpie.framing import Crop, TrackPoint
from pocketmagpie.keys import Key, Keyed, check_within
from pocketmagpie.moves import Use as Moved
from pocketmagpie.order import Seed
from pocketmagpie.sound import Decibels
from pocketmagpie.state import Seconds, State, frame_at
from pocketmagpie.steady import Steady
from pocketmagpie.timing import Playback, Speed

MOST_AT_ONCE = 3
POSITION = Keyed(-1, 2)
SCALE = Keyed(0.01, 4)
OPACITY = Keyed(0, 1)
LONGEST_EDGE = 4

KeyedNumber = float | list[Key]

ROUNDING_NOISE = 1e-6


class InsetBox(State):
    x: Annotated[KeyedNumber, POSITION] = Field(
        default=0.5, description="Centre, from the left edge."
    )
    y: Annotated[KeyedNumber, POSITION] = Field(
        default=0.5, description="Centre, from the top edge."
    )
    width: float = Field(gt=0, le=LONGEST_EDGE, description="Of the frame's width.")
    height: float = Field(gt=0, le=LONGEST_EDGE, description="Of the frame's height.")
    scale: Annotated[KeyedNumber, SCALE] = Field(default=1, description="Of the box.")
    opacity: Annotated[KeyedNumber, OPACITY] = Field(
        default=1, description="0 is clear, 1 is solid."
    )

    def keyed(self) -> dict[str, Any]:
        return {
            name: [key.model_dump() for key in value]
            for name in ("x", "y", "scale", "opacity")
            if isinstance(value := getattr(self, name), list)
        }

    def largest_scale(self) -> float:
        return max(timing.values(self.scale))

    def still_edges(self) -> tuple[float, float, float, float]:
        scale = self.largest_scale()
        wide, high = self.width * scale, self.height * scale
        x, y = timing.values(self.x)[0], timing.values(self.y)[0]
        return x - wide / 2, y - high / 2, x + wide / 2, y + high / 2


class Flash(State):
    colour: Colour = "white"
    seconds: float = Field(default=0.04, gt=0, le=1)


class Paint(State):
    canvas: Colour | None = Field(
        default=None,
        description="black, white or #rrggbb: a plain screen that the picture is "
        "painted on. Left out: it is painted over what is under the inset, which plays "
        "on until the paint covers it.",
    )
    sketch: float = Field(
        default=0,
        ge=0,
        le=0.8,
        description="The part of the time in which a pencil draws the edges and the "
        "shading. The brush starts before the pencil is done. 0 is no pencil.",
    )
    pencil: Colour = Field(
        default="#2b2b2b",
        description="The pencil's colour. A light one, for a dark canvas, shades the "
        "light parts in place of the dark ones.",
    )
    brush: float = Field(
        default=0.055,
        ge=0.01,
        le=0.2,
        description="The width of the widest brush, a part of the box's height. The "
        "finer brushes after it follow its size.",
    )
    detail: Fraction = Field(
        default=1,
        description="How far the finer brushes go: 0 stops after the widest one, 1 "
        "ends with the small shapes.",
    )
    loose: Fraction = Field(
        default=0.6,
        description="How much a hand is seen: lines that miss and are drawn again, "
        "first colours that are off and put right later, and rough parts away from "
        "the subject. 0 is careful all over.",
    )
    focus: tuple[Fraction, Fraction] | None = Field(
        default=None,
        description="[x, y] of the subject in the box, which is finished last and "
        "with the most care. Left out: where the picture stands out the most.",
    )
    relief: Fraction = Field(
        default=1, description="How much light and shadow the thick paint has."
    )
    hold: Seconds = Field(
        default=0.1,
        ge=0,
        description="Seconds the finished painting stays before the inset ends.",
    )
    seed: Seed = 0


class Inset(State):
    shot: str
    file: str
    in_: float = Field(alias="in")
    out: float
    from_: Seconds = Field(alias="from", ge=0)
    to: Seconds
    box: InsetBox
    speed: Speed = 1
    freeze: bool = False
    reverse: bool = False
    sound: Decibels | None = None
    clean: Decibels | None = None
    low_cut: float | None = None
    crops: dict[str, Crop] = Field(default_factory=dict)
    moves: list[Moved] = Field(default_factory=list)
    subject: Subject | None = None
    track: list[TrackPoint] = Field(default_factory=list)
    gamma: Gamma | None = None
    steady: Steady | None = None
    matte: Mask | None = None
    window: bool = False
    blend: Blend = Field(default="normal", exclude_if=lambda blend: blend == "normal")
    fill: Colour | None = Field(default=None, exclude_if=lambda fill: fill is None)
    flash: Flash | None = Field(default=None, exclude_if=lambda flash: flash is None)
    paint: Paint | None = Field(default=None, exclude_if=lambda paint: paint is None)
    grade: Grade = Field(
        default_factory=Grade, exclude_if=lambda grade: grade.is_neutral
    )

    @property
    def playback(self) -> Playback:
        return Playback(self.speed, self.reverse, self.freeze)

    def check_keys(self, fps: float) -> None:
        check_within(self.box.keyed(), self.from_, self.to, fps, "inset's time")


def footage(speed: Speed, length: Seconds, *, freeze: bool) -> Seconds:
    return 0 if freeze else timing.clip_time(speed, length)


def crowded(found: list[Inset], fps: float) -> str | None:
    edges = sorted(
        {frame_at(edge, fps) for inset in found for edge in (inset.from_, inset.to)}
    )
    for first, last in pairwise(edges):
        on = [
            number
            for number, inset in enumerate(found, 1)
            if frame_at(inset.from_, fps) <= first and last <= frame_at(inset.to, fps)
        ]
        if len(on) > MOST_AT_ONCE:
            names = ", ".join(map(str, on))
            return (
                f"Insets {names} are on screen together from {first / fps:.2f} to "
                f"{last / fps:.2f} s, and only {MOST_AT_ONCE} can be at once, the most "
                "that a final was timed with. Fix: move one so that they don't overlap"
            )
    return None


def matte_names(found: Iterable[Inset]) -> list[str]:
    return [each.matte.matte for each in found if each.matte]
