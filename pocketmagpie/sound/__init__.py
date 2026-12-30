from typing import Annotated, Any, Literal

from pydantic import (
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
)

from pocketmagpie.library import name_rule
from pocketmagpie.state import Seconds, State

Decibels = float

SOUND_NAME = name_rule("a-z0-9_")
LOUDEST_DECIBELS = 24
QUIETEST_DECIBELS = -100
LONGEST_SECONDS = 3600
MEASURED_SECONDS = 30


Align = Literal["start", "peak"]
VoicesKept = Literal["out", "only"]

PanPosition = Annotated[float, Field(ge=-1, le=1, strict=True)]
PanPath = Annotated[list[PanPosition], Field(min_length=2, max_length=2)]


def _explain_pan(given: Any, check: ValidatorFunctionWrapHandler) -> Any:
    try:
        return check(given)
    except ValidationError:
        raise ValueError(
            "pan is a number from -1 (left) to 1 (right), or two of them: [from, to]"
        ) from None


Pan = Annotated[PanPosition | PanPath, WrapValidator(_explain_pan)]


class Spoken(State):
    start: Seconds = Field(ge=0)
    end: Seconds = Field(ge=0)
    text: str


class Placed(State):
    sound: str = Field(pattern=SOUND_NAME)
    at: Seconds = Field(ge=0)
    volume: Decibels = Field(default=0, ge=QUIETEST_DECIBELS, le=LOUDEST_DECIBELS)
    fade_in: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    fade_out: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    length: Seconds | None = Field(default=None, gt=0, le=LONGEST_SECONDS)
    align: Align = Field(
        default="start",
        description="start: the sound begins at `at`. peak: its loudest moment in "
        f"its first {MEASURED_SECONDS} s is at `at`, or for a kit sound the moment "
        "it is meant to meet the picture.",
    )
    typing_of: str | None = Field(
        default=None,
        exclude_if=lambda clip: clip is None,
        description="The clip whose typing this sounds: written by pmag edit typing, "
        "which replaces such sounds when run again.",
    )
    pan: Pan = Field(
        default=0.0,
        exclude_if=lambda pan: pan == 0,
        description="-1 is left, 0 the middle, 1 right. [from, to]: it moves evenly "
        "from one to the other over the sound's whole length, also when the reel cuts it.",
    )
    voice: bool = Field(
        default=False,
        exclude_if=lambda voice: not voice,
        description="The sound is speech: the song is ducked under it, and pmag "
        "captions writes its words.",
    )

    @property
    def pan_ends(self) -> tuple[float, float]:
        if isinstance(self.pan, list):
            return self.pan[0], self.pan[1]
        return self.pan, self.pan
