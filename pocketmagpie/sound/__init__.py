from typing import Literal

from pydantic import Field

from pocketmagpie.library import name_rule
from pocketmagpie.sound.facts import MEASURED_SECONDS
from pocketmagpie.state import Seconds, State

Decibels = float

SOUND_NAME = name_rule("a-z0-9_")
LOUDEST_DECIBELS = 24
QUIETEST_DECIBELS = -100
LONGEST_SECONDS = 3600


Align = Literal["start", "peak"]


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
        f"its first {MEASURED_SECONDS} s is at `at`.",
    )
