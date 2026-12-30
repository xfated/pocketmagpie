from collections.abc import Iterable
from itertools import pairwise
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from pocketmagpie import timing
from pocketmagpie.colour import Gamma, Grade
from pocketmagpie.effects.base import Blend, Colour, Fraction, MadeBy, Mask
from pocketmagpie.effects.halftone import Print
from pocketmagpie.flicker import RemoveFlicker
from pocketmagpie.framing import Box as Subject
from pocketmagpie.framing import Crop, TrackPoint
from pocketmagpie.keys import Key, Keyed, check_within
from pocketmagpie.moves import Use as Moved
from pocketmagpie.order import Seed
from pocketmagpie.sound import Decibels, VoicesKept
from pocketmagpie.state import Seconds, State, frame_at
from pocketmagpie.steady import Steadying
from pocketmagpie.timing import Playback, Speed
from pocketmagpie.zones import Zones

MOST_AT_ONCE = 6
POSITION = Keyed(-2, 3, overshoot=(-1, 2))
SCALE = Keyed(0.01, 16, overshoot=(0.01, 4))
OPACITY = Keyed(0, 1)
ROTATION = Keyed(-720, 720)
SOFT = Keyed(0, 0.1)
LONGEST_EDGE = 4
LARGEST_SCALE_DRAWN = 4
LARGEST_EDGE_DRAWN_IN_FRAMES = 4
LEAST_GROUND_DEPTH = 0.02

KeyedNumber = float | list[Key]

ROUNDING_NOISE = 1e-6


class Rest(State):
    x: float = Field(ge=POSITION.low, le=POSITION.high)
    y: float = Field(ge=POSITION.low, le=POSITION.high)
    scale: float = Field(ge=SCALE.low, le=SCALE.high)


class InsetBox(State):
    x: Annotated[KeyedNumber, POSITION] = Field(
        default=0.5, description="Centre, from the left edge."
    )
    y: Annotated[KeyedNumber, POSITION] = Field(
        default=0.5, description="Centre, from the top edge."
    )
    width: float = Field(gt=0, le=LONGEST_EDGE, description="Of the frame's width.")
    height: float = Field(gt=0, le=LONGEST_EDGE, description="Of the frame's height.")
    scale: Annotated[KeyedNumber, SCALE] = Field(
        default=1,
        description="Of the box. Above 4 only with keys, unless width and height times "
        "the scale are at most 4.",
    )
    opacity: Annotated[KeyedNumber, OPACITY] = Field(
        default=1, description="0 is clear, 1 is solid."
    )
    rotation: Annotated[KeyedNumber, ROTATION] = Field(
        default=0,
        exclude_if=lambda rotation: rotation == 0,
        description="Degrees, clockwise, around the centre. The shadow turns with "
        "the box, and its x and y with it. Not with window.",
    )
    motion_blur: Fraction = Field(
        default=0,
        exclude_if=lambda shutter: shutter == 0,
        description="Blurs the inset along the movement of its keyed x and y (scale "
        "and rotation do not smear): the part of a frame that the shutter is open, "
        "0.5 as on a film camera. A slanted movement blurs softer, on both axes. "
        "Not with window.",
    )
    soft: Annotated[KeyedNumber, SOFT] = Field(
        default=0,
        exclude_if=lambda soft: soft == 0,
        description="How far out of focus the inset is, its edge and shadow too, as a "
        "part of the frame's height. pmag scene-sharpness measures what a cut-out needs. "
        "With keyed scale or a rotation it also fades out at the frame's edge, so make "
        "the box reach further. Not with window or matte_over frame.",
    )
    rest: Rest | None = Field(
        default=None,
        exclude_if=lambda rest: rest is None,
        description="{x, y, scale}: where the box is before it grows. pmag edit "
        "typing --inset writes it with its keys, and starts from it when run again.",
    )

    @model_validator(mode="after")
    def _a_still_box_is_drawn_whole(self) -> "InsetBox":
        if not isinstance(self.scale, list) and self.enlarged_when_shown() > 1:
            raise ValueError(
                f"scale {self.scale:g} needs keys: without them this box goes up to "
                f"{self.drawn_scale():g}. Fix: use a smaller scale and crop the clip"
            )
        return self

    def keyed(self) -> dict[str, Any]:
        return {
            name: [key.model_dump() for key in value]
            for name in ("x", "y", "scale", "opacity", "rotation", "soft")
            if isinstance(value := getattr(self, name), list)
        }

    def largest_scale(self) -> float:
        return max(timing.values(self.scale))

    def drawn_scale(self) -> float:
        whole = LARGEST_EDGE_DRAWN_IN_FRAMES / max(self.width, self.height)
        return min(self.largest_scale(), max(LARGEST_SCALE_DRAWN, whole))

    def enlarged_when_shown(self) -> float:
        return self.largest_scale() / self.drawn_scale()

    def still_edges(self) -> tuple[float, float, float, float]:
        scale = self.largest_scale()
        wide, high = self.width * scale, self.height * scale
        x, y = timing.values(self.x)[0], timing.values(self.y)[0]
        return x - wide / 2, y - high / 2, x + wide / 2, y + high / 2


class Flash(State):
    colour: Colour = "white"
    seconds: float = Field(default=0.04, gt=0, le=1)

    def frames(self, fps: float) -> int:
        return max(1, round(self.seconds * fps))


class Ground(State):
    x: float = Field(
        default=0.4,
        ge=-3,
        le=3,
        description="How far right the top of the shape falls, in heights of the shape.",
    )
    y: float = Field(
        default=-0.15,
        ge=-2,
        le=2,
        description="How far down it falls, in heights of the shape: below 0 away from "
        "the camera, above 0 towards it. At least 0.02 from 0, where the ground would be a line.",
    )
    fade: Fraction = Field(
        default=0.6, description="The part of the opacity that is gone at the far end."
    )

    @field_validator("y")
    @classmethod
    def _ground_has_depth(cls, y: float) -> float:
        if abs(y) < LEAST_GROUND_DEPTH:
            raise ValueError(
                f"must be {LEAST_GROUND_DEPTH} or more, or -{LEAST_GROUND_DEPTH} or less"
            )
        return y


class Shadow(State):
    size: float = Field(
        default=0.03, ge=0, le=0.2, description="The blur, part of the frame's height."
    )
    opacity: Fraction = 0.5
    colour: Colour = "black"
    x: float = Field(
        default=0,
        ge=-0.5,
        le=0.5,
        description="How far right it falls, part of the frame's height.",
    )
    y: float = Field(
        default=0.012,
        ge=-0.5,
        le=0.5,
        description="How far down it falls, part of the frame's height.",
    )
    ground: Ground | None = Field(
        default=None,
        exclude_if=lambda ground: ground is None,
        description="Lays the shadow on the ground from the lowest point of the shape.",
    )


class Outline(State):
    width: float = Field(
        default=0.0015,
        gt=0,
        le=0.02,
        description="The width of the line, part of the frame's height, at the box's "
        "largest scale. A thin line gets thicker where an inset grows past "
        "scale 4 and past 4 times the frame's width or height.",
    )
    colour: Colour = "white"
    torn: Fraction = Field(
        default=0,
        exclude_if=lambda torn: torn == 0,
        description="0 is a clean line; above it, the edge of torn paper, and how "
        "ragged.",
    )


class Paint(State):
    kind: Literal[
        "oil", "watercolour", "marker", "pencil", "ink", "charcoal", "outline"
    ] = Field(
        default="oil",
        description="What it is drawn with. oil: thick brush strokes. watercolour: "
        "washes that spread, under a thin line. marker: flat bright colour under a "
        "pen line. pencil: a graphite sketch, fine lines and soft grey shading. ink: "
        "lines, with solid blacks in the subject and hatching behind it. charcoal: "
        "broad soft lines and grainy tone. outline: only the subject's clean lines.",
    )
    tier: Literal["quick", "medium", "full"] = Field(
        default="full",
        description="How far the picture gets. quick: the subject alone, rough, for a "
        "transition of 0.5 to 1 s. medium: the subject and what is round it, 1 to "
        "2.5 s. full: the whole picture, 2.5 s or more.",
    )
    subject: Annotated[list[tuple[Fraction, Fraction]], Field(min_length=3)] | None = (
        Field(
            default=None,
            description="[[x, y], ...]: points round the main subject, parts of the "
            "box, which is drawn first and with the most care. A rough outline will do: "
            "it is fitted to the subject's edges. Left out: what stands out near the "
            "middle.",
        )
    )
    canvas: Colour | None = Field(
        default=None,
        description="black, white or #rrggbb: a plain screen that the picture is "
        "drawn on. Left out: it is drawn over what is under the inset, which plays on.",
    )
    line: Colour | None = Field(
        default=None,
        description="The colour of the lines, for oil of the sketch. Left out: light "
        "on a dark canvas, dark on a light one, and over a shot light for pencil, ink, "
        "charcoal and outline.",
    )
    sketch: float = Field(
        default=0,
        ge=0,
        le=0.8,
        description="For oil: the part of the time in which a pencil draws first. "
        "0 is no pencil.",
    )
    brush: float = Field(
        default=0.055,
        ge=0.02,
        le=0.2,
        description="For oil: the width of the widest brush, a part of the box's "
        "height. The finer brushes follow its size.",
    )
    loose: Fraction = Field(
        default=0.6,
        description="How much a hand is seen: unsteady lines, uneven edges, and in oil "
        "first colours that are off and put right later. 0 is careful all over.",
    )
    relief: Fraction = Field(
        default=1,
        description="For oil: how much light and shadow the thick paint has.",
    )
    hold: Seconds = Field(
        default=0.1,
        ge=0,
        description="Seconds the finished picture stays before the inset ends.",
    )
    seed: Seed = 0


MatteOver = Literal["box", "frame"]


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
    voices: VoicesKept | None = Field(
        default=None, exclude_if=lambda kept: kept is None
    )
    crops: dict[str, Crop] = Field(default_factory=dict)
    moves: list[Moved] = Field(default_factory=list)
    subject: Subject | None = None
    track: list[TrackPoint] = Field(default_factory=list)
    gamma: Gamma | None = None
    steady: Steadying | None = None
    remove_flicker: RemoveFlicker = Field(
        default="auto", exclude_if=lambda chosen: chosen == "auto"
    )
    matte: Mask | None = None
    within: Mask | None = Field(default=None, exclude_if=lambda within: within is None)
    matte_over: MatteOver = Field(default="box", exclude_if=lambda over: over == "box")
    window: bool = False
    blend: Blend = Field(default="normal", exclude_if=lambda blend: blend == "normal")
    fill: Colour | None = Field(default=None, exclude_if=lambda fill: fill is None)
    flash: Flash | None = Field(default=None, exclude_if=lambda flash: flash is None)
    shadow: Shadow | None = Field(
        default=None, exclude_if=lambda shadow: shadow is None
    )
    paint: Paint | None = Field(default=None, exclude_if=lambda paint: paint is None)
    outline: Outline | None = Field(
        default=None, exclude_if=lambda outline: outline is None
    )
    grade: Grade = Field(
        default_factory=Grade, exclude_if=lambda grade: grade.is_neutral
    )
    zones: Zones = Field(default_factory=list, exclude_if=lambda zones: not zones)
    print: Print | None = Field(default=None, exclude_if=lambda made: made is None)
    in_shot: bool = Field(default=False, exclude_if=lambda in_shot: not in_shot)
    made_by: MadeBy | None = Field(default=None, exclude_if=lambda made: made is None)

    @property
    def mattes(self) -> list[Mask]:
        return [mask for mask in (self.matte, self.within) if mask]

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
    return [mask.matte for each in found for mask in each.mattes]
