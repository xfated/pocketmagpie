from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import Key, Keyed
from pocketmagpie.sound import Decibels
from pocketmagpie.state import Seconds, State

SONG_LOUDEST_DECIBELS = 6
SONG_QUIETEST_DECIBELS = -60
SONG_LEVEL = Keyed(SONG_QUIETEST_DECIBELS, SONG_LOUDEST_DECIBELS)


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
