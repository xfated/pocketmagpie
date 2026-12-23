from typing import Annotated, Any, Literal

from pydantic import (
    Field,
    ValidationError,
    ValidatorFunctionWrapHandler,
    WrapValidator,
    model_validator,
)

from pocketmagpie.library import name_rule
from pocketmagpie.state import Seconds, State

Decibels = float

SOUND_NAME = name_rule("a-z0-9_")
LOUDEST_DECIBELS = 24
QUIETEST_DECIBELS = -100
LONGEST_SECONDS = 3600
MEASURED_SECONDS = 30
ECHO_QUIETEST_DECIBELS = -30
MOST_ECHOES = 8


Align = Literal["start", "peak"]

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


class Echo(State):
    delay: Seconds = Field(ge=0.01, le=1, strict=True)
    strength: float = Field(ge=0, le=0.9, strict=True)

    @property
    def repeats(self) -> list[float]:
        quietest = 10 ** (ECHO_QUIETEST_DECIBELS / 20)
        fading = [self.strength**number for number in range(1, MOST_ECHOES + 1)]
        return [level for level in fading if level >= quietest]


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
    low_cut: float | None = Field(
        default=None,
        ge=20,
        le=2000,
        strict=True,
        exclude_if=lambda hertz: hertz is None,
        description="Hz: sound below this goes.",
    )
    high_cut: float | None = Field(
        default=None,
        ge=1000,
        le=20000,
        strict=True,
        exclude_if=lambda hertz: hertz is None,
        description="Hz: sound above this goes.",
    )
    echo: Echo | None = Field(
        default=None,
        exclude_if=lambda echo: echo is None,
        description="Repeats of the sound, each `delay` seconds after the last and "
        "`strength` times as loud. The sound ends that much later.",
    )

    @model_validator(mode="after")
    def _high_above_low(self) -> "Placed":
        if self.low_cut and self.high_cut and self.high_cut <= self.low_cut:
            raise ValueError("high_cut must be above low_cut")
        return self

    @property
    def tail(self) -> Seconds:
        if self.echo is None:
            return 0
        return round(len(self.echo.repeats) * self.echo.delay, 6)

    @property
    def pan_ends(self) -> tuple[float, float]:
        if isinstance(self.pan, list):
            return self.pan[0], self.pan[1]
        return self.pan, self.pan
