import math
import random
from collections import Counter
from collections.abc import Callable, Iterable
from typing import Annotated, Any, NamedTuple

from pydantic import AfterValidator, Field, TypeAdapter, ValidationError

from pocketmagpie import effects_menu
from pocketmagpie.chat import KIT
from pocketmagpie.edit import wrong_fields
from pocketmagpie.state import Folder, State, UserError

PLACES = ("opening", "join", "moment", "ending", "stretch")
FACTS = {
    "person": "a person",
    "animal": "an animal",
    "thing": "one object that is the subject",
    "landmark": "a known building or sight",
    "sky": "open sky",
    "water": "sea, lake, river or pool",
    "light": "the sun or another strong light",
    "opening": "a window, door or arch to look through",
    "lines": "long clear lines or fine shapes, as of a bridge or branches",
    "wide": "a wide view",
    "outline": "one whole, clear subject to cut out",
    "crossing": "someone or something close passes across the whole picture",
    "still": "the camera holds still",
    "skyline": "mountains or buildings against the sky",
    "mirror": "still water that mirrors the view",
    "rain": "rain or puddles",
    "night": "it is night",
    "lamps": "lamps or other small bright lights",
    "fast": "fast movement",
    "new_light": "the next shot has another light, such as dusk after day",
    "colours": "several clearly different colours",
    "many": "many different clips to show at once",
    "aerial": "seen from high up",
    "driving": "filmed from a moving vehicle",
    "screen": "it is about something on a phone or computer screen",
    "place_names": "names of places to show or say",
    "numbers": "a number to tell",
    "words": "words to put on screen",
    "same_framing": "two shots framed the same",
    "dark_shape": "a large dark shape, such as a silhouette",
    "falling_water": "a waterfall or pouring water",
    "pieces": "two or more separate whole things to cut out",
    "empty_place": "the same take also shows the place without them there",
    "upright_video": "the finished video is upright",
    "wide_video": "the finished video is wide",
}
KNOWN = f"places are {', '.join(PLACES)}; facts are " + ", ".join(
    f"{fact} ({meaning})" for fact, meaning in FACTS.items()
)
MOST_MOMENTS = 12
SHOWN = 8
LEAST_OTHERS = 3
HELPER = 1
INDEX = f"{effects_menu.EFFECTS_SKILL}/effects-index.json"


def _one_of(kind: str, known: tuple[str, ...]) -> Callable[[str], str]:
    def check(value: str) -> str:
        if value not in known:
            raise ValueError(f"'{value}' isn't a {kind}")
        return value

    return check


Place = Annotated[str, AfterValidator(_one_of("place", PLACES))]
Fact = Annotated[str, AfterValidator(_one_of("fact", tuple(FACTS)))]


class Entry(State):
    at: list[Place]
    needs: list[Fact] = Field(default_factory=list)
    next: list[Fact] = Field(default_factory=list)
    suits: list[Fact] = Field(default_factory=list)
    bold: int
    plain: str


class Moment(State):
    at: str
    place: Place
    shows: list[Fact]
    next: list[Fact] = Field(default_factory=list)


class Match(NamedTuple):
    score: float
    moment: Moment
    why: list[str]


MOMENTS = TypeAdapter(
    Annotated[list[Moment], Field(min_length=1, max_length=MOST_MOMENTS)]
)


def index() -> dict[str, Entry]:
    return TypeAdapter(dict[str, Entry]).validate_json((KIT / INDEX).read_text())


def _checked_moments(given: str) -> list[Moment]:
    try:
        return MOMENTS.validate_json(given)
    except ValidationError as error:
        said = "; ".join(wrong_fields(error, ["moments"]))
        raise UserError(
            f"{said}. Fix: give a list such as "
            '[{"at": "2.68", "place": "join", "shows": ["sky"], "next": ["water"]}]; '
            f"{KNOWN}"
        ) from None


def _rarity(entries: dict[str, Entry]) -> dict[str, float]:
    carried = Counter(
        fact
        for entry in entries.values()
        for fact in {*entry.needs, *entry.next, *entry.suits}
    )
    return {fact: math.log(len(entries) / count) for fact, count in carried.items()}


def _match(entry: Entry, moment: Moment, rarity: dict[str, float]) -> Match | None:
    either = {*moment.shows, *moment.next}
    suiting = [fact for fact in entry.suits if fact in either]
    if (
        moment.place not in entry.at
        or not set(entry.needs) <= set(moment.shows)
        or not set(entry.next) <= set(moment.next)
        or (entry.suits and not suiting)
    ):
        return None
    needed = [rarity[fact] for fact in entry.needs + entry.next]
    half_the_rarest = max((rarity[fact] for fact in suiting), default=0) / 2
    why = list(dict.fromkeys(entry.needs + entry.next + suiting))
    return Match(math.fsum([*needed, half_the_rarest]), moment, why)


def _row(name: str, entry: Entry, match: Match) -> dict[str, Any]:
    return {
        "at": match.moment.at,
        "name": name,
        "plain": entry.plain,
        "why": match.why,
        "bold": entry.bold,
        "recipe": effects_menu.recipe_row(name, entry.plain)["recipe"],
    }


def _in_turn(queues: list[list[str]], wanted: int) -> list[tuple[int, str]]:
    picked: dict[str, int] = {}
    while len(picked) < wanted:
        before = len(picked)
        for number, queue in enumerate(queues):
            name = next((each for each in queue if each not in picked), None)
            if name and len(picked) < wanted:
                picked[name] = number
        if len(picked) == before:
            break
    return [(number, name) for name, number in picked.items()]


def _best(matches: Iterable[Match | None]) -> Match | None:
    return max(filter(None, matches), key=lambda match: match.score, default=None)


def fit(folder: Folder, given: str) -> dict[str, list[Any]]:
    moments = _checked_moments(given)
    tie = random.Random(effects_menu.plan_seed(folder))
    entries = index()
    rarity = _rarity(entries)
    ties = {name: tie.random() for name in sorted(entries)}
    loved_names = effects_menu.liked(entries)
    unwanted = effects_menu.disliked(entries)
    found = {
        name: [_match(entry, moment, rarity) for moment in moments]
        for name, entry in entries.items()
        if name not in unwanted and (name in loved_names or entry.bold > HELPER)
    }

    def ranked(matches: dict[str, Match | None]) -> dict[str, Match]:
        fitting = {name: match for name, match in matches.items() if match}
        return dict(
            sorted(fitting.items(), key=lambda each: (-each[1].score, ties[each[0]]))
        )

    loved = ranked({name: _best(found[name]) for name in found.keys() & loved_names})
    others = [
        ranked({name: found[name][number] for name in found.keys() - loved_names})
        for number in range(len(moments))
    ]
    wanted = max(SHOWN - len(loved), LEAST_OTHERS)
    return {
        "loved": [_row(name, entries[name], match) for name, match in loved.items()]
        + effects_menu.saved_rows(),
        "suggested": [
            _row(name, entries[name], others[number][name])
            for number, name in _in_turn([list(each) for each in others], wanted)
        ],
        "nothing_for": [
            moment.at
            for number, moment in enumerate(moments)
            if not any(matches[number] for matches in found.values())
        ],
    }
