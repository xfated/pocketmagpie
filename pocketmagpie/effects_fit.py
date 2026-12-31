import random
from collections import Counter
from collections.abc import Callable, Sequence
from types import NoneType
from typing import Annotated, Any, Literal, NamedTuple, Self, get_args

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from pocketmagpie import effect_choices, effect_examples, effect_recipes
from pocketmagpie.analyse import saved_movements
from pocketmagpie.chat import KIT
from pocketmagpie.edit import wrong_fields
from pocketmagpie.effect_choices import EffectChoice
from pocketmagpie.motion import Move
from pocketmagpie.proxies import clips
from pocketmagpie.scan import moving_video
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    refuse_unknown_clip,
)

Place = Literal["opening", "join", "moment", "ending", "stretch"]
YesNo = Literal["yes", "no"]
Side = Literal["shot", "next"]
Camera = Literal["still", "sideways", "up_down", "forward", "back", "shaky"]
Behind = Literal["dark", "bright", "mixed", "busy"]
Kind = Literal["effect", "text style", "text animation"]
Transition = Literal[
    "cut",
    "camera_move",
    "light",
    "blend",
    "opening",
    "pieces",
    "thing_in_the_shot",
    "material",
    "collage",
]
Form = Literal["in_succession", "stacked"]
Job = Literal["hit", "soft", "carry", "notice", "remember", "play"]
Movement = Literal[
    "swipes",
    "moves_across",
    "zooms",
    "spins",
    "tilts",
    "flashes",
    "fades",
    "shakes",
    "stutters",
    "blurs",
    "tears",
    "breaks_up",
    "pops",
    "grows",
    "shrinks",
    "follows",
    "draws",
    "flies",
    "bends",
    "glows",
    "changes_colour",
    "repeats",
    "changes_speed",
    "freezes",
    "stays_still",
    "only_sound",
]
Suit = Literal[
    "faces",
    "people",
    "groups",
    "animals",
    "landscapes",
    "city",
    "buildings",
    "water",
    "sky",
    "objects",
    "food",
    "vehicles",
    "distinct_colours",
    "lights",
    "strong_lines",
    "separate_parts",
    "calm",
    "messy_detail",
    "anything",
]
Has = Literal[
    "words",
    "place_names",
    "numbers",
    "many_clips",
    "screen",
    "same_framing",
    "same_shape",
    "empty_place",
    "from_the_air",
]
HAS: dict[Has, str] = {
    "words": "words to put on screen",
    "place_names": "names of places to show or say",
    "numbers": "a number to tell",
    "many_clips": "many different clips to show at once",
    "screen": "it is about something on a phone or computer screen",
    "same_framing": "both shots are framed the same",
    "same_shape": "one simple shape or movement is large in both shots, such as a sun and a wheel",
    "empty_place": "the same take also shows the place without them",
    "from_the_air": "filmed from high up, as by a drone",
}
LOOKS = {
    "clean": "simple and smooth",
    "glow": "light, flares and flashes",
    "glass": "clear glass",
    "film": "old film, tape or cinema",
    "camera": "seen through a camera or its screen",
    "paper": "paper, print and stickers",
    "drawn": "drawn or painted lines",
    "tiles": "tiles, blocks and pieces",
    "collage": "several clips at once",
    "cutouts": "people or things cut out",
    "colour": "play with colour",
    "words": "lettering",
    "maps": "maps and routes",
    "magic": "something impossible happens in the place itself",
    "punchy": "hard hits on the beat",
    "dreamy": "soft and slow",
}
JOBS: dict[Job, str] = {
    "hit": "land hard, as where the song opens up",
    "soft": "stay quiet and gentle",
    "carry": "what moves, looks or shines here leads into the next picture",
    "notice": "point the eye at one thing",
    "remember": "bring back an earlier place or time",
    "play": "make them smile",
}
MOVES: dict[Movement, str] = {
    "swipes": "the whole picture slides or whips away",
    "moves_across": "something or light passes over the picture",
    "zooms": "the view moves closer or further away",
    "spins": "the picture turns round or rolls over",
    "tilts": "a picture or word swings at an angle",
    "flashes": "a sudden blink or burst of light",
    "fades": "something slowly appears, disappears or changes",
    "shakes": "the picture or a line trembles",
    "stutters": "movement goes in jerky steps",
    "blurs": "the picture goes soft or smears",
    "tears": "paper or the picture rips",
    "breaks_up": "the picture splits into blocks or pieces",
    "pops": "something suddenly appears or disappears",
    "grows": "something gets bigger or opens up",
    "shrinks": "something gets smaller",
    "follows": "something stays with a moving thing",
    "draws": "lines or shapes draw themselves",
    "flies": "something flies through the air",
    "bends": "shapes bend, stretch or ripple",
    "glows": "light shines or spreads softly",
    "changes_colour": "colours change or look different",
    "repeats": "copies or a moment show again",
    "changes_speed": "time runs faster or slower",
    "freezes": "the film stops for a moment",
    "stays_still": "something simply stands there",
    "only_sound": "only something to hear",
}
ANYTHING: Suit = "anything"
SUITS: dict[Suit, str] = {
    "faces": "someone's face large in the picture",
    "people": "people small, far or from behind",
    "groups": "two or more people",
    "animals": "an animal is the subject",
    "landscapes": "land, sea or sky out in nature",
    "city": "streets and skylines of a town",
    "buildings": "a building, bridge or monument",
    "water": "sea, river, pool or wet ground",
    "sky": "mostly sky",
    "objects": "a single thing",
    "food": "food or drinks",
    "vehicles": "a vehicle or its inside",
    "distinct_colours": "a few strong, clearly different colours",
    "lights": "lamps, neon or glints",
    "strong_lines": "long clear lines",
    "separate_parts": "parts that stand clearly apart, such as windows",
    "calm": "few details",
    "messy_detail": "leaves, crowds or clutter",
    "anything": "any picture will do",
}
SUBJECT_SUITS: dict[str, Suit] = {
    "people": "groups",
    "animal": "animals",
    "vehicle": "vehicles",
    "food": "food",
    "object": "objects",
    "building": "buildings",
    "water": "water",
    "sky": "sky",
}
SCENERY_SUBJECTS = ("view", "building", "water", "sky")
BEHIND: dict[Behind, str] = {
    "dark": "calm and dark or dim",
    "bright": "calm and bright",
    "mixed": "large dark and large bright parts",
    "busy": "many small details",
}
MOST_MOMENTS = 12
MOST_SOUNDS = 3
SHOWN_OF_A_KIND = 6
SHOWN_FOR_A_MOMENT = 2
LEAST_OTHERS = 3
HELPER = 1
POINTS_FOR_A_NEED = 0.5
POINTS_FOR_A_LIKED_LOOK = 2
POINTS_FOR_THE_JOB = 2
POINTS_FOR_A_SUITED_TAG = 0.5
POINTS_LOST_FOR_A_REPEATED_LOOK = 0.5
SECONDS_FROM_THE_CUT = 0.25
ONE_INSTANT = 0.001
LONGEST_UNMEASURED_END: Seconds = 1
ROUNDED_TIME: Seconds = 0.01
INDEX = f"{effect_recipes.EFFECTS_SKILL}/effects-index.json"
ONLY_WHERE = "Use it only as the condition says."
MAKE_ANEW = (
    "An idea to make anew for this video, with its own shapes, clips and timing. "
    "Never paste saved settings."
)
CAMERA_OF_MOVE: dict[Move, Camera] = {
    "static": "still",
    "pan_left": "sideways",
    "pan_right": "sideways",
    "tilt_up": "up_down",
    "tilt_down": "up_down",
    "push_in": "forward",
    "pull_out": "back",
    "jolt": "shaky",
}


class Shown(State):
    subject: Literal[
        "person",
        "people",
        "animal",
        "vehicle",
        "food",
        "object",
        "building",
        "view",
        "water",
        "sky",
    ] = Field(
        description="what one looks at first. people: two or more. food: also drinks. "
        "vehicle: also its inside. building: also a bridge or monument. object: any "
        "other single thing. view: a street, room, crowd, land or city as a whole"
    )
    cut_out: Literal["whole", "part", "several", "no"] = Field(
        description="whole: one thing or person, all of it in the picture, uncovered, "
        "with a clear edge. part: the same, but a bit is cut off or covered. several: "
        "two or more separate ones, each at least a quarter of the picture high or "
        "wide. no: tiny, tangled, blurred, or a view, water or sky"
    )
    room: Literal["above", "below", "beside", "none"] = Field(
        default="none",
        description="where, seen from the subject, a big word would fit on a plain area",
    )
    horizon: Literal["none", "flat", "shaped"] = Field(
        default="none",
        description="land, sea or city against open sky. shaped: hills, towers or roofs",
    )
    lines: YesNo = Field(
        default="no",
        description="two or more long lines, side by side or towards one point, across "
        "half the picture",
    )
    opening: YesNo = Field(
        default="no",
        description="a window, door, arch or tunnel at least a quarter of the picture "
        "high, with another place or the sky in it",
    )
    water: Literal["none", "mirror", "calm", "wild", "falling"] = Field(
        default="none",
        description="mirror: something is upside down in it, also in a wet street",
    )
    light: Literal["none", "sun", "flame", "lamps", "neon", "glints"] = Field(
        default="none",
        description="the strongest light that is itself in the picture. neon: also "
        "coloured signs and stage lights. glints: sparkles on water, metal or glass",
    )
    dark_shape: YesNo = Field(
        default="no",
        description="something large and nearly black against something bright",
    )
    colours: Literal["one", "many", "no"] = Field(
        default="no",
        description="one: one strong colour covers half the picture. many: three or "
        "more strong colours in separate areas",
    )
    crosser: YesNo = Field(
        default="no",
        description="someone or a vehicle close by passes across most of the picture",
    )
    face: Literal["close", "small", "away", "none"] | None = Field(
        default=None,
        description="of the people shown. close: a face large in the picture. small: "
        "small or far off. away: seen from behind. none: no face",
    )
    parts: YesNo = Field(
        default="no",
        description="parts that stand clearly apart, such as roofs, windows or stalls",
    )
    detail: Literal["calm", "messy"] | None = Field(
        default=None,
        description="calm: few details. messy: leaves, crowds or clutter",
    )
    place: Literal["nature", "city", "inside"] | None = Field(
        default=None, description="where the picture was taken"
    )


class Shot(Shown):
    clip: str | None = None
    time: Seconds | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _names_a_time_with_its_clip(self) -> Self:
        if (self.clip is None) != (self.time is None):
            raise ValueError("clip and time go together")
        return self


class Moment(State):
    at: str
    place: Place
    shot: Shot
    next: Shot | None = None
    job: Job | None = None
    behind: Behind | None = None
    has: list[Has] = Field(default_factory=list)


Conditions = dict[Side, dict[str, list[str]]]


class WayToWork(State):
    places: list[Place] = Field(default_factory=list)
    shot: dict[str, list[str]] = Field(default_factory=dict)
    next: dict[str, list[str]] = Field(default_factory=dict)

    def is_for(self, place: Place) -> bool:
        return not self.places or place in self.places

    @property
    def conditions(self) -> Conditions:
        return {"shot": self.shot, "next": self.next}


class Entry(State):
    kind: Kind = "effect"
    transition: Transition | None = None
    form: Form | None = None
    parts: list[str] = Field(default_factory=list)
    places: list[Place] = Field(min_length=1)
    needs: list[WayToWork] = Field(default_factory=list)
    asks: Conditions = Field(default_factory=dict)
    has: list[Has] = Field(default_factory=list)
    jobs: list[Job] = Field(default_factory=list)
    looks: list[str] = Field(default_factory=list)
    moves: list[Movement] = Field(min_length=1, max_length=3)
    bold: int = Field(ge=HELPER, le=3)
    plain: str = Field(min_length=1)
    suits: list[Suit] = Field(default_factory=lambda: [ANYTHING], min_length=1)
    wrong_on: list[Suit] = Field(default_factory=list)
    not_because: str = ""
    on: Side | None = None
    sounds: dict[str, str] = Field(default_factory=dict, max_length=MOST_SOUNDS)

    @model_validator(mode="after")
    def _keeps_anything_alone(self) -> Self:
        if "anything" in self.wrong_on or (
            "anything" in self.suits and len(self.suits) > 1
        ):
            raise ValueError("anything stands alone, and only in suits")
        return self


class Match(NamedTuple):
    score: float
    moment: Moment
    why: list[str]
    warning: str = ""


Matches = dict[str, Match]


MOMENTS = TypeAdapter(
    Annotated[list[Moment], Field(min_length=1, max_length=MOST_MOMENTS)]
)
EXAMPLE = (
    '[{"at": "2.68", "place": "join", "shot": {"clip": "c004", "time": 4.2, '
    '"subject": "view", "cut_out": "no", "water": "mirror"}, "next": {"clip": '
    '"c011", "time": 1, "subject": "building", "cut_out": "part"}, "job": "carry"}]'
)


def _values_of(annotation: Any) -> tuple[str, ...]:
    if NoneType in get_args(annotation):
        annotation, _ = get_args(annotation)
    return get_args(annotation)


def words_for_a_shot() -> str:
    return "; ".join(
        f"{name} ({', '.join(_values_of(field.annotation))}): {field.description}"
        for name, field in Shown.model_fields.items()
    )


def tags_of(shot: Shown) -> set[Suit]:
    shown: dict[Suit, bool] = {
        "faces": shot.face == "close",
        "people": shot.face in ("small", "away")
        or (shot.face == "none" and _is_a_person(shot)),
        "landscapes": shot.place == "nature" and shot.subject in SCENERY_SUBJECTS,
        "city": shot.place == "city" and shot.subject in SCENERY_SUBJECTS,
        "water": shot.water != "none",
        "distinct_colours": shot.colours == "many",
        "lights": shot.light in ("lamps", "neon", "glints"),
        "strong_lines": shot.lines == "yes",
        "separate_parts": shot.parts == "yes",
        "calm": shot.detail == "calm",
        "messy_detail": shot.detail == "messy",
    }
    subject = SUBJECT_SUITS.get(shot.subject)
    return {tag for tag, is_shown in shown.items() if is_shown} | (
        {subject} if subject else set()
    )


def _is_a_person(shot: Shown) -> bool:
    return shot.subject in ("person", "people")


def _is_a_person_seen_somehow(shot: Shown) -> bool:
    return _is_a_person(shot) and shot.face is None


def _wrong_however_the_face_is_seen(entry: Entry) -> bool:
    return {"faces", "people"} <= set(entry.wrong_on)


def listed(meanings: dict[Any, str]) -> str:
    return ", ".join(f"{word} ({meaning})" for word, meaning in meanings.items())


def index() -> dict[str, Entry]:
    return TypeAdapter(dict[str, Entry]).validate_json((KIT / INDEX).read_text())


def sounds_for(names: Sequence[str]) -> dict[str, dict[str, str]]:
    entries = index()
    by_key = {
        effect_choices.name_key(earlier): meant.now
        for earlier, meant in effect_recipes.earlier_names().items()
    } | {effect_choices.name_key(name): name for name in entries}

    def todays(name: str) -> str:
        found = by_key.get(effect_choices.name_key(name))
        if found not in entries:
            raise UserError(
                f"There is no effect called {name}. Fix: use a name from the effects "
                "skill"
            )
        return found

    return {name: entries[name].sounds for name in map(todays, names)}


def _checked_moments(given: str) -> list[Moment]:
    try:
        moments = MOMENTS.validate_json(given)
    except ValidationError as error:
        said = "; ".join(wrong_fields(error, ["moments"]))
        raise UserError(
            f"{said}. Fix: give a list such as {EXAMPLE}. Places are "
            f"{', '.join(get_args(Place))}. A shot has {words_for_a_shot()}. job is one "
            f"of {listed(JOBS)}. has takes {listed(HAS)}. behind is one of {listed(BEHIND)}"
        ) from None
    for moment in moments:
        if (moment.place == "join") != (moment.next is not None):
            raise UserError(
                f"{moment.at}: a join has shot and next, any other place only shot. "
                "Fix: say how the shot after the join begins in next, or leave it out"
            )
        if moment.place == "ending" and moment.job == "carry":
            raise UserError(
                f"{moment.at}: an ending has no next picture to carry into. Fix: give "
                "another job, or leave it out"
            )
        if moment.place == "join" and moment.behind:
            raise UserError(
                f"{moment.at}: words over a join are a moment of their own. Fix: give "
                "behind to that moment, and leave it out of the join"
            )
    return moments


def _checked_looks(given: Sequence[str], option: str) -> set[str]:
    looks = {word.strip() for each in given for word in each.split(",")}
    if not looks <= LOOKS.keys():
        raise UserError(f"{option} takes {listed(LOOKS)}. Fix: name one or more")
    return looks


def _measured_camera(folder: Folder, shot: Shot, at_its_end: bool) -> Camera | None:
    if shot.clip is None or shot.time is None:
        return None
    files = {str(file.clip): file for file in clips(folder)}
    refuse_unknown_clip(shot.clip, files)
    file = files[shot.clip]
    if file.kind == "photo":
        return "still"
    length = moving_video(file).duration
    if shot.time > length + ROUNDED_TIME:
        raise UserError(
            f"{shot.clip} is {length:g} seconds long, so it has no {shot.time:g}. "
            "Fix: give a time inside the clip"
        )
    away = -SECONDS_FROM_THE_CUT if at_its_end else SECONDS_FROM_THE_CUT
    instant = min(max(0, shot.time + away), length)
    since = max(0, instant - LONGEST_UNMEASURED_END)
    [movement] = saved_movements(folder, [(shot.clip, since, instant + ONE_INSTANT)])
    if movement is None or movement.camera is None:
        return None
    _, last_measured = movement.camera
    return CAMERA_OF_MOVE[last_measured]


Seen = dict[Side, dict[str, str | None]]


def _seen(folder: Folder, moment: Moment) -> Seen:
    def side(shot: Shot, at_its_end: bool) -> dict[str, str | None]:
        words = shot.model_dump(include=set(Shown.model_fields))
        return words | {"camera": _measured_camera(folder, shot, at_its_end)}

    seen: Seen = {"shot": side(moment.shot, at_its_end=moment.next is not None)}
    seen["shot"]["behind"] = moment.behind
    if moment.next:
        seen["next"] = side(moment.next, at_its_end=False)
    return seen


def _how_it_is_built(entry: Entry) -> dict[str, Any]:
    return entry.model_dump(
        include={"transition", "form", "parts"}, exclude_defaults=True
    )


def _shots_it_plays_on(entry: Entry, moment: Moment) -> list[Shot]:
    shots: dict[Side, Shot] = {"shot": moment.shot}
    if moment.next:
        shots["next"] = moment.next
    return [shots[entry.on]] if entry.on in shots else list(shots.values())


def _warning(entry: Entry, shots: list[Shot]) -> str:
    tags = set().union(*map(tags_of, shots))
    wrong = [tag for tag in entry.wrong_on if tag in tags]
    if not wrong and _wrong_however_the_face_is_seen(entry):
        wrong = ["people"] if any(map(_is_a_person_seen_somehow, shots)) else []
    if not wrong:
        return ""
    return entry.not_because or f"Not for {', '.join(wrong)}"


def _match(
    entry: Entry, moment: Moment, seen: Seen, liked_looks: set[str]
) -> Match | None:
    def met(conditions: Conditions) -> list[str]:
        return [
            f"{side}: {word} {seen[side][word]}"
            for side, wanted in conditions.items()
            for word, values in wanted.items()
            if side in seen and seen[side][word] in values
        ]

    def unanswered(conditions: Conditions) -> list[str]:
        return [
            f"check that {side} has {word} {' or '.join(values)}"
            for side, wanted in conditions.items()
            for word, values in wanted.items()
            if side in seen and seen[side][word] is None
        ]

    ways = [
        (needed, unknown)
        for each in entry.needs or [WayToWork()]
        if each.is_for(moment.place)
        and len(needed := met(each.conditions))
        + len(unknown := unanswered(each.conditions))
        == len(each.shot) + len(each.next)
    ]
    if (
        moment.place not in entry.places
        or not set(entry.has) <= set(moment.has)
        or (moment.job and entry.jobs and moment.job not in entry.jobs)
        or not ways
    ):
        return None
    needed, unknown = min(ways, key=lambda way: (len(way[1]), -len(way[0])))
    asked = met(entry.asks)
    liked = [f"they like {look}" for look in entry.looks if look in liked_looks]
    has = [f"has {each}" for each in entry.has]
    job = [f"job: {moment.job}"] if moment.job in entry.jobs else []
    shots = _shots_it_plays_on(entry, moment)
    tags = set().union(*map(tags_of, shots))
    suited = [tag for tag in entry.suits if tag in tags]
    suits = [f"suits {tag}" for tag in suited]
    score = (
        POINTS_FOR_A_NEED * (len(needed) + len(has))
        + POINTS_FOR_A_SUITED_TAG * len(suited)
        + len(asked)
        + (POINTS_FOR_A_LIKED_LOOK if liked else 0)
        + (POINTS_FOR_THE_JOB if job else 0)
    )
    why = list(dict.fromkeys([*job, *liked, *needed, *asked, *suits, *has, *unknown]))
    return Match(score, moment, why, _warning(entry, shots))


def _row(name: str, entry: Entry, match: Match) -> dict[str, Any]:
    warning = {"warning": match.warning} if match.warning else {}
    row = {
        "at": match.moment.at,
        "name": name,
        "plain": entry.plain,
        "why": match.why,
        "bold": entry.bold,
        "suits": entry.suits,
        "recipe": effect_recipes.recipe_row(name, entry.plain)["recipe"],
    }
    sounds = {"sounds": entry.sounds} if entry.sounds else {}
    return row | sounds | _how_it_is_built(entry) | warning


def _picked_in_turn(
    of_each_moment: Sequence[Matches],
    looks_of: Callable[[str], list[str]],
    wanted: int,
) -> Matches:
    picked: Matches = {}
    used: Counter[str] = Counter()

    def left(matches: Matches) -> list[str]:
        return [name for name in matches if name not in picked]

    def pick_the_best_of(matches: Matches) -> None:
        def worth(name: str) -> float:
            repeats = max((used[look] for look in looks_of(name)), default=0)
            return matches[name].score - POINTS_LOST_FOR_A_REPEATED_LOOK * repeats

        best = max(left(matches), key=worth)
        picked[best] = matches[best]
        used.update(looks_of(best))

    while len(picked) < wanted and any(map(left, of_each_moment)):
        waiting = list(of_each_moment)
        while waiting and len(picked) < wanted:
            scarcest = min(waiting, key=lambda matches: len(left(matches)))
            waiting = [matches for matches in waiting if matches is not scarcest]
            if left(scarcest):
                pick_the_best_of(scarcest)
    return picked


def _answered(choice: EffectChoice | None) -> dict[str, Any]:
    if choice is None:
        return {"choice": "liked"}
    said = {
        "choice": choice.choice,
        "condition": choice.condition,
        "guide": choice.guide,
    }
    return {key: value for key, value in said.items() if value}


def _with_how_to_use(row: dict[str, Any]) -> dict[str, Any]:
    said = [ONLY_WHERE] if "condition" in row else []
    if "guide" in row or "show" in row:
        said.append(MAKE_ANEW)
    return row | ({"use": " ".join(said)} if said else {})


def _limited_to_its_kinds(choice: EffectChoice) -> dict[str, Any]:
    kinds = f"Only in these kinds of video: {', '.join(choice.video_types)}"
    return {
        "choice": "sometimes",
        "condition": choice.condition or kinds,
        "video_types": choice.video_types,
    }


def _saved_parts(
    video_types: Sequence[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    choices = effect_choices.as_kept()
    found: list[dict[str, Any]] = []
    taken = []
    for row in effect_recipes.saved_rows():
        choice = effect_choices.for_saved_part(row["name"], row["about"], choices)
        if choice is None:
            found.append(row | _answered(choice))
            continue
        taken.append(choice.effect)
        is_elsewhere = video_types and not effect_choices.holds_for(choice, video_types)
        if choice.choice == "disliked" or is_elsewhere:
            continue
        chosen_texts = {
            effect_choices.name_key(text) for text in (choice.effect, choice.guide)
        }
        if effect_choices.name_key(row["about"]) in chosen_texts:
            row = row | {"about": ""}
        if effect_choices.name_key(row["name"]) != effect_choices.name_key(
            choice.effect
        ):
            row = row | {"name": choice.effect}
        answer = _answered(choice)
        if choice.video_types and not video_types:
            answer |= _limited_to_its_kinds(choice)
        found.append(row | answer)
    return found, taken


def _liked_own_names(
    choices: dict[str, EffectChoice], listed_elsewhere: Sequence[str]
) -> list[dict[str, Any]]:
    elsewhere = set(map(effect_choices.name_key, listed_elsewhere))
    return [
        {"name": each.effect} | _answered(each)
        for key, each in choices.items()
        if each.choice != "disliked" and key not in elsewhere
    ]


def menu(video_types: Sequence[str] = (), *, with_tags: bool = False) -> dict[str, Any]:
    choices = {
        effect_choices.name_key(each.effect): each
        for each in effect_choices.for_video(video_types)
    }

    def choice_of(name: str) -> EffectChoice | None:
        return choices.get(effect_choices.name_key(name))

    offered = {
        name: entry
        for name, entry in sorted(index().items())
        if not ((choice := choice_of(name)) and choice.choice == "disliked")
    }

    def described(name: str, entry: Entry) -> dict[str, Any]:
        if with_tags:
            return entry.model_dump(include={"looks", "jobs", "bold", "moves"}) | {
                "has_example": name in effect_examples.examples()
            }
        return {"recipe": effect_recipes.recipe_row(name, entry.plain)["recipe"]}

    def rows(kind: Kind, of_joins: bool | None = None) -> list[dict[str, Any]]:
        return [
            {"name": name, "plain": entry.plain}
            | described(name, entry)
            | _how_it_is_built(entry)
            | (_answered(choice) if (choice := choice_of(name)) else {})
            for name, entry in offered.items()
            if entry.kind == kind
            and (of_joins is None or ("join" in entry.places) == of_joins)
        ]

    found: dict[str, Any] = {
        "transitions": rows("effect", of_joins=True),
        "effects": rows("effect", of_joins=False),
    }
    if not with_tags:
        return found
    return found | {
        "text_styles": rows("text style"),
        "text_animations": rows("text animation"),
        "words": {"looks": LOOKS, "jobs": JOBS, "moves": MOVES},
    }


def fit(
    folder: Folder,
    given: str,
    likes: Sequence[str] = (),
    dislikes: Sequence[str] = (),
    video_types: Sequence[str] = (),
) -> dict[str, list[Any]]:
    moments = _checked_moments(given)
    liked_looks = _checked_looks(likes, "--likes")
    disliked_looks = _checked_looks(dislikes, "--dislikes")
    seed = effect_recipes.plan_seed(folder)
    entries = index()
    choices = {
        effect_choices.name_key(each.effect): each
        for each in effect_choices.for_video(video_types)
    }

    def choice_of(name: str) -> EffectChoice | None:
        return choices.get(effect_choices.name_key(name))

    answered = {name: found for name in entries if (found := choice_of(name))}
    unwanted = {name for name, found in answered.items() if found.choice == "disliked"}
    loved_names = {
        name
        for name, found in answered.items()
        if name not in unwanted and not found.only_rules_out
    }

    offered = [
        name
        for name in sorted(entries)
        if name not in unwanted
        and (name in loved_names or not disliked_looks & set(entries[name].looks))
    ]
    random.Random(seed).shuffle(offered)

    def is_too_small_alone(name: str, moment: Moment) -> bool:
        entry = entries[name]
        return (
            entry.kind == "effect"
            and entry.bold == HELPER
            and moment.place != "join"
            and name not in loved_names
            and not liked_looks & set(entry.looks)
        )

    seen = [_seen(folder, moment) for moment in moments]
    fitting = [
        {
            name: match
            for name in offered
            if not is_too_small_alone(name, moment)
            and (match := _match(entries[name], moment, what, liked_looks))
            and (name in loved_names or not match.warning)
        }
        for moment, what in zip(moments, seen, strict=True)
    ]
    loved = {
        name: max(at_moments, key=lambda match: (not match.warning, match.score))
        for name in offered
        if name in loved_names
        and (at_moments := [matches[name] for matches in fitting if name in matches])
    }

    def is_a(kind: Kind, name: str) -> bool:
        return entries[name].kind == kind

    def looks_of(name: str) -> list[str]:
        return entries[name].looks

    def suggested(kind: Kind, joins: bool, at_least: int, of_a_moment: int) -> Matches:
        others = [
            {
                name: match
                for name, match in matches.items()
                if name not in loved and is_a(kind, name)
            }
            for moment, matches in zip(moments, fitting, strict=True)
            if (moment.place == "join") == joins
        ]
        loved_here = sum(
            (match.moment.place == "join") == joins
            and is_a(kind, name)
            and not match.warning
            for name, match in loved.items()
        )
        wanted = max(at_least - loved_here, LEAST_OTHERS, of_a_moment * len(others))
        return _picked_in_turn(others, looks_of, wanted)

    chosen: dict[str, Matches] = {
        "transitions": suggested(
            "effect", True, SHOWN_OF_A_KIND, of_a_moment=SHOWN_FOR_A_MOMENT
        ),
        "effects": suggested(
            "effect", False, SHOWN_OF_A_KIND, of_a_moment=SHOWN_FOR_A_MOMENT
        ),
        "text_styles": suggested("text style", False, LEAST_OTHERS, of_a_moment=0),
        "text_animations": suggested(
            "text animation", False, LEAST_OTHERS, of_a_moment=0
        ),
    }

    def moments_served_as_well(name: str) -> list[Moment]:
        of_its_kind = [
            match
            for matches in (loved, *chosen.values())
            for other, match in matches.items()
            if entries[other].kind == entries[name].kind
        ]

        def weakest_score_at(moment: Moment) -> float:
            scores = [match.score for match in of_its_kind if match.moment is moment]
            return max(min(scores, default=0), POINTS_FOR_A_NEED)

        return [
            moment
            for moment, matches in zip(moments, fitting, strict=True)
            if name in matches
            and not matches[name].warning
            and matches[name].score >= weakest_score_at(moment)
        ]

    def rows(matches: Matches) -> list[dict[str, Any]]:
        return [
            _row(name, entries[name], match)
            | {
                "also_at": [
                    moment.at
                    for moment in moments_served_as_well(name)
                    if moment is not match.moment
                ]
            }
            | (_answered(choice) if (choice := choice_of(name)) else {})
            for name, match in matches.items()
        ]

    position = {id(moment): number for number, moment in enumerate(moments)}

    def in_the_plans_order(matches: Matches) -> Matches:
        return dict(
            sorted(matches.items(), key=lambda each: position[id(each[1].moment)])
        )

    def has_an_effect(moment: Moment, matches: Matches) -> bool:
        return any(
            name in loved and is_a("effect", name) and not match.warning
            for name, match in matches.items()
        ) or any(
            match.moment is moment
            or any(served is moment for served in moments_served_as_well(name))
            for kind in ("transitions", "effects")
            for name, match in chosen[kind].items()
        )

    best_first = dict(sorted(loved.items(), key=lambda each: -each[1].score))
    saved_parts, taken = _saved_parts(video_types)
    all_loved = [
        *rows(best_first),
        *saved_parts,
        *_liked_own_names(choices, [*entries, *taken]),
    ]
    all_loved.sort(key=lambda row: row["choice"] == "sometimes")
    return {
        "loved": [_with_how_to_use(row) for row in all_loved],
        **{kind: rows(in_the_plans_order(found)) for kind, found in chosen.items()},
        "nothing_for": [
            moment.at
            for moment, matches in zip(moments, fitting, strict=True)
            if not has_an_effect(moment, matches)
        ],
    }
