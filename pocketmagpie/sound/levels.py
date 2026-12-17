from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import Key, Keyed
from pocketmagpie.sound import Decibels
from pocketmagpie.state import Seconds, State

SONG_LEVEL = Keyed(-60, 6)
SongLevel = Annotated[Annotated[float, Field(strict=True)] | list[Key], SONG_LEVEL]


class Duck(State):
    threshold: Decibels = Field(ge=-60, le=0, strict=True)
    ratio: float = Field(ge=1, le=20, strict=True)
    attack: Seconds = Field(ge=0.01, le=2, strict=True)
    release: Seconds = Field(ge=0.01, le=2, strict=True)


class Mix(State):
    song_volume: SongLevel = 0
    duck: Duck | None = None
