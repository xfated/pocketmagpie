import difflib
from functools import lru_cache
from typing import Annotated, Any, NamedTuple

from pydantic import AfterValidator, Discriminator, Field, Tag

from pocketmagpie import maps
from pocketmagpie.maps import folded
from pocketmagpie.state import State

MOST_CANDIDATES = 10
CLOSE_ENOUGH = 0.8
PLACE_NAME, GIVEN_PLACE = "place-name", "given-place"
HAND_FORM = '{"name": "Hakone", "latitude": 35.2, "longitude": 139.0}'
HAND_HINT = (
    f"For a place the data lacks, give one the user confirmed by hand: {HAND_FORM}"
)
PLACE_HELP = (
    "Only a place the user typed or confirmed: a full name as `pmag maps find` prints "
    f"it, or, for one the data lacks, {HAND_FORM}."
)


class Entry(NamedTuple):
    place: maps.Place
    full: str
    name: str
    others: frozenset[str]
    inside: frozenset[str]


@lru_cache(maxsize=2)
def _entries(land: maps.Land) -> list[Entry]:
    return [
        Entry(
            place,
            folded(place.full),
            folded(place.name),
            frozenset(map(folded, place.other_names)),
            frozenset(map(folded, place.inside)),
        )
        for place in land.places
    ]


def _parts(query: str, inside: str | None) -> tuple[str, list[str]]:
    name, *around = (folded(part) for part in query.split(","))
    return name, [part for part in [*around, folded(inside or "")] if part]


def _tier(entry: Entry, typed: str, name: str) -> int | None:
    if typed.casefold() in (entry.place.name.casefold(), entry.place.full.casefold()):
        return 0
    if name == entry.name:
        return 1
    return 2 if name in entry.others else None


def find(query: str, inside: str | None = None) -> list[maps.Place]:
    name, around = _parts(query, inside)
    pool = [
        entry
        for entry in _entries(maps.land())
        if all(p in entry.inside for p in around)
    ]
    typed = query.split(",")[0].strip()
    ranked = [
        (tier, -entry.place.size, entry.place.full, entry.place)
        for entry in pool
        if (tier := _tier(entry, typed, name)) is not None
    ]
    if not ranked:
        close = set(
            difflib.get_close_matches(
                name, {entry.name for entry in pool}, MOST_CANDIDATES, CLOSE_ENOUGH
            )
        )
        ranked = [
            (3, -entry.place.size, entry.place.full, entry.place)
            for entry in pool
            if entry.name in close
        ]
    return [place for *_, place in sorted(ranked, key=lambda each: each[:3])][
        :MOST_CANDIDATES
    ]


def _listed(found: list[maps.Place]) -> str:
    return "; ".join(f"{place.full} ({place.kind})" for place in found)


def resolve(typed: str) -> maps.Place:
    land = maps.land()
    if exact := land.by_full_name.get(typed):
        return exact
    name, around = _parts(typed, None)
    entries = _entries(land)
    whole = [entry.place for entry in entries if entry.full == folded(typed)]
    named = whole or [
        entry.place
        for entry in entries
        if (name == entry.name or name in entry.others)
        and all(part in entry.inside for part in around)
    ]
    if len(named) == 1:
        return named[0]
    if named:
        raise ValueError(
            f"{typed!r} could be several places: {_listed(find(typed))}. Fix: use one "
            "full name"
        )
    close = find(typed)
    meant = f" Close: {_listed(close)}." if close else ""
    raise ValueError(
        f"there is no place {typed!r} in the map data.{meant} Fix: run pmag maps find. "
        f"{HAND_HINT}"
    )


def _full_name(typed: str) -> str:
    return resolve(typed).full


class GivenPlace(State):
    name: str = Field(min_length=1, max_length=100, description=PLACE_HELP)
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


def _which_form(value: Any) -> str:
    return PLACE_NAME if isinstance(value, str) else GIVEN_PLACE


PlaceSetting = Annotated[
    Annotated[str, AfterValidator(_full_name), Tag(PLACE_NAME)]
    | Annotated[GivenPlace, Tag(GIVEN_PLACE)],
    Discriminator(_which_form),
]


class Spot(NamedTuple):
    label: str
    latitude: float
    longitude: float
    shape: int | None

    @property
    def point(self) -> tuple[float, float]:
        return maps.mercator(self.longitude, self.latitude)


def spot(place: str | GivenPlace) -> Spot:
    if isinstance(place, GivenPlace):
        return Spot(place.name, place.latitude, place.longitude, None)
    found = resolve(place)
    return Spot(found.full, found.latitude, found.longitude, found.shape)
