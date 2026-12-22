from collections.abc import Iterable
from itertools import pairwise
from typing import Annotated, Any

from pydantic import Field

from pocketmagpie import timing
from pocketmagpie.colour import Gamma, Grade
from pocketmagpie.effects.base import Blend, Colour, Mask
from pocketmagpie.framing import Box as Subject
from pocketmagpie.framing import Crop, TrackPoint
from pocketmagpie.keys import Key, Keyed, check_within
from pocketmagpie.moves import Use as Moved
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
