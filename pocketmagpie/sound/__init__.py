from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import Key, Keyed
from pocketmagpie.library import name_rule
from pocketmagpie.state import Seconds, State

Decibels = float

SOUND_NAME = name_rule("a-z0-9_")
LOUDEST_DECIBELS = 24
QUIETEST_DECIBELS = -100
LONGEST_SECONDS = 3600
SONG_LOUDEST_DECIBELS = 6
SONG_QUIETEST_DECIBELS = -60
SONG_LEVEL = Keyed(SONG_QUIETEST_DECIBELS, SONG_LOUDEST_DECIBELS)


class Placed(State):
    sound: str = Field(pattern=SOUND_NAME)
    at: Seconds = Field(ge=0)
    volume: Decibels = Field(default=0, ge=QUIETEST_DECIBELS, le=LOUDEST_DECIBELS)
    fade_in: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    fade_out: Seconds = Field(default=0, ge=0, le=LONGEST_SECONDS)
    length: Seconds | None = Field(default=None, gt=0, le=LONGEST_SECONDS)


class Duck(State):
    threshold: Decibels = Field(ge=-60, le=0, strict=True)
    ratio: float = Field(ge=1, le=20, strict=True)
    attack: Seconds = Field(ge=0.01, le=2, strict=True)
    release: Seconds = Field(ge=0.01, le=2, strict=True)


class Mix(State):
    song_volume: Annotated[
        Annotated[float, Field(strict=True)] | list[Key], SONG_LEVEL
    ] = 0
    duck: Duck | None = None
