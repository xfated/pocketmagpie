from pydantic import Field

from pocketmagpie.state import Seconds, State

Decibels = float

SOUND_NAME = r"^[a-z0-9_]{1,40}$"
LOUDEST_DECIBELS = 24
QUIETEST_DECIBELS = -100
LONGEST_SECONDS = 3600


class Placed(State):
    sound: str = Field(pattern=SOUND_NAME)
    at: Seconds = Field(ge=0)
    volume: Decibels = Field(default=0, ge=QUIETEST_DECIBELS, le=LOUDEST_DECIBELS)
    fade_in: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    fade_out: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    length: Seconds | None = Field(default=None, gt=0, le=LONGEST_SECONDS)
