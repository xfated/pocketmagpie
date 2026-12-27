from typing import Annotated, ClassVar

from pydantic import Field

from pocketmagpie.cutouts import Of, Target
from pocketmagpie.sam import Guess
from pocketmagpie.state import Fraction, State

Grow = Annotated[float, Field(ge=-0.05, le=0.2)]
GROW_HELP = (
    "Moves the cut-out's edge outwards, a part of the height. Below 0 trims it, which "
    "takes off a rim of the old background."
)


class PointedObject(State):
    at: tuple[Fraction, Fraction] = Field(
        description="A point on the object, as parts of the clip's picture: x from the left edge, y from the top. The same --at as `pmag cutouts`."
    )
    of: Of = Field(
        default=Of.things,
        exclude_if=lambda of: of == Of.things,
        description="people: a person. things: any object, such as a tree or a car.",
    )
    guess: Guess = Field(
        default=Guess.best,
        exclude_if=lambda guess: guess == Guess.best,
        description="Only for things with cutouts.engine sam: which of the model's guesses of what is at `at` to keep. best: its top score. largest: the one that covers most of the picture, for a point that gives only a part. The same --guess as `pmag cutouts`.",
    )
    also: tuple[tuple[Fraction, Fraction], ...] = Field(
        default=(),
        exclude_if=lambda points: not points,
        description="Only for things with cutouts.engine sam: more points of the first frame that belong to the object too, for a cut-out that missed a part. The same --also as `pmag cutouts`.",
    )
    without: tuple[tuple[Fraction, Fraction], ...] = Field(
        default=(),
        exclude_if=lambda points: not points,
        description="Only for things with cutouts.engine sam: points of the first frame that do not belong to the object. The same --without as `pmag cutouts`.",
    )

    every_frame: bool = Field(
        default=False,
        exclude_if=lambda every: not every,
        description="Only for people, and only off a Mac: search every frame for them instead of following those found on the first, for someone who comes in later. Takes about four times as long. The same --every-frame as `pmag cutouts`.",
    )

    @property
    def target(self) -> Target:
        return Target(
            self.of, self.at, self.guess, self.also, self.without, self.every_frame
        )


class ZoneOutline(State):
    zone: int = Field(
        ge=1,
        description="The number of a zone of the shot that has a shape or an object.",
    )


class SoftObject(PointedObject):
    reaches_blurred_bars: ClassVar[bool] = False
    soft: Fraction = Field(
        default=0.01, description="The width of the edge, a part of the height."
    )
    grow: Grow = Field(
        default=0, exclude_if=lambda grown: grown == 0, description=GROW_HELP
    )
