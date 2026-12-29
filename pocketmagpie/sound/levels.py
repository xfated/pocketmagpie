from typing import Annotated

from pydantic import Field

from pocketmagpie.keys import Key, Keyed
from pocketmagpie.sound import Decibels
from pocketmagpie.state import Seconds, State

SONG_LEVEL = Keyed(-60, 6)
SongLevel = Annotated[Annotated[float, Field(strict=True)] | list[Key], SONG_LEVEL]
MUFFLED = Keyed(0, 1)
Muffled = Annotated[Annotated[float, Field(strict=True)] | list[Key], MUFFLED]


class Duck(State):
    threshold: Decibels = Field(ge=-60, le=0, strict=True)
    ratio: float = Field(ge=1, le=20, strict=True)
    attack: Seconds = Field(ge=0.01, le=2, strict=True)
    release: Seconds = Field(ge=0.01, le=2, strict=True)
    lead: Seconds = Field(
        default=0, ge=0, le=2, strict=True, exclude_if=lambda lead: lead == 0
    )


MUFFLED_ABOVE_HERTZ = 500


class Mix(State):
    song_volume: SongLevel = 0
    duck: Duck | None = None
    song_muffled: Muffled = Field(default=0, exclude_if=lambda amount: amount == 0)
    muffled_above: float = Field(
        default=MUFFLED_ABOVE_HERTZ,
        ge=200,
        le=2000,
        strict=True,
        exclude_if=lambda hertz: hertz == MUFFLED_ABOVE_HERTZ,
    )
