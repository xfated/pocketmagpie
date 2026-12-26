import random
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Annotated, Any, Literal, NamedTuple, Self, get_args

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from pocketmagpie import effects_menu
from pocketmagpie.analyse import saved_movements
from pocketmagpie.chat import KIT
from pocketmagpie.edit import wrong_fields
from pocketmagpie.motion import Move
from pocketmagpie.presets import check_formats, presets
from pocketmagpie.project import project_settings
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
VideoShape = Literal["wide", "upright"]
Behind = Literal["dark", "bright", "mixed", "busy"]
Kind = Literal["effect", "text style", "text animation"]
Job = Literal["hit", "soft", "carry", "notice", "remember", "play"]
Has = Literal[
    "words",
    "place_names",
    "numbers",
    "many_clips",
    "screen",
    "same_framing",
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
    "carry": "what moves, looks or shines here leads into the next picture, so never at the ending",
    "notice": "point the eye at one thing",
    "remember": "bring back an earlier place or time",
    "play": "make them smile",
}
BEHIND: dict[Behind, str] = {
    "dark": "calm and dark or dim",
    "bright": "calm and bright",
    "mixed": "large dark and large bright parts",
    "busy": "many small details",
}
MOST_MOMENTS = 12
SHOWN_OF_A_KIND = 6
SHOWN_FOR_A_MOMENT = 2
LEAST_OTHERS = 3
SHOWN_OF_A_TEXT_KIND = 3
HELPER = 1
POINTS_FOR_A_NEED = 0.5
POINTS_FOR_A_LIKED_LOOK = 2
POINTS_FOR_THE_JOB = 2
POINTS_LOST_FOR_A_REPEATED_LOOK = 0.5
SECONDS_FROM_THE_CUT = 0.25
ONE_INSTANT = 0.001
LONGEST_UNMEASURED_END: Seconds = 1
ROUNDED_TIME: Seconds = 0.01
INDEX = f"{effects_menu.EFFECTS_SKILL}/effects-index.json"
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


class Entry(State):
    kind: Kind = "effect"
    places: list[Place] = Field(min_length=1)
    needs: Conditions = Field(default_factory=dict)
    asks: Conditions = Field(default_factory=dict)
    has: list[Has] = Field(default_factory=list)
    jobs: list[Job] = Field(default_factory=list)
    shape: VideoShape | None = None
    looks: list[str] = Field(default_factory=list)
    bold: int = Field(ge=HELPER, le=3)
    plain: str = Field(min_length=1)


class Match(NamedTuple):
    score: float
    moment: Moment
    why: list[str]


MOMENTS = TypeAdapter(
    Annotated[list[Moment], Field(min_length=1, max_length=MOST_MOMENTS)]
)
EXAMPLE = (
    '[{"at": "2.68", "place": "join", "shot": {"clip": "c004", "time": 4.2, '
    '"subject": "view", "cut_out": "no", "water": "mirror"}, "next": {"clip": '
    '"c011", "time": 1, "subject": "building", "cut_out": "part"}, "job": "carry", "has": ["words"]}]'
)


def words_for_a_shot() -> str:
    return "; ".join(
        f"{name} ({', '.join(get_args(field.annotation))}): {field.description}"
        for name, field in Shown.model_fields.items()
    )


def listed(meanings: dict[Any, str]) -> str:
    return ", ".join(f"{word} ({meaning})" for word, meaning in meanings.items())


def index() -> dict[str, Entry]:
    return TypeAdapter(dict[str, Entry]).validate_json((KIT / INDEX).read_text())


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
    return moments


def _checked_looks(given: Sequence[str], option: str) -> set[str]:
    looks = {word.strip() for each in given for word in each.split(",")}
    if not looks <= LOOKS.keys():
        raise UserError(f"{option} takes {listed(LOOKS)}. Fix: name one or more")
    return looks


def _shapes_of_the_video(folder: Folder) -> set[VideoShape]:
    found = presets(folder)
    names = project_settings(folder).formats or found.defaults.formats
    check_formats(found, names)
    sizes = [found.formats[name].shape() for name in names]
    return {"wide" if width > height else "upright" for width, height in sizes}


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

    unknown = [
        f"check that {side} has {word} {' or '.join(values)}"
        for side, wanted in entry.needs.items()
        for word, values in wanted.items()
        if side in seen and seen[side][word] is None
    ]
    needed = met(entry.needs)
    if (
        moment.place not in entry.places
        or not set(entry.has) <= set(moment.has)
        or (moment.job and entry.jobs and moment.job not in entry.jobs)
        or len(needed) + len(unknown) < sum(map(len, entry.needs.values()))
    ):
        return None
    asked = met(entry.asks)
    loved = [f"they like {look}" for look in entry.looks if look in liked_looks]
    has = [f"has {each}" for each in entry.has]
    job = [f"job: {moment.job}"] if moment.job in entry.jobs else []
    score = (
        POINTS_FOR_A_NEED * (len(needed) + len(has))
        + len(asked)
        + (POINTS_FOR_A_LIKED_LOOK if loved else 0)
        + (POINTS_FOR_THE_JOB if job else 0)
    )
    why = list(dict.fromkeys([*job, *loved, *needed, *asked, *has, *unknown]))
    return Match(score, moment, why)


def _row(
    name: str, entry: Entry, match: Match, has_both_shapes: bool
) -> dict[str, Any]:
    only_for = [f"only for the {entry.shape} format"] if entry.shape else []
    return {
        "at": match.moment.at,
        "name": name,
        "plain": entry.plain,
        "why": match.why + (only_for if has_both_shapes else []),
        "bold": entry.bold,
        "recipe": effects_menu.recipe_row(name, entry.plain)["recipe"],
    }


def _picked_in_turn(
    of_each_moment: Sequence[dict[str, Match]],
    looks_of: Callable[[str], list[str]],
    wanted: int,
) -> dict[str, Match]:
    picked: dict[str, Match] = {}
    used: Counter[str] = Counter()

    def left(matches: dict[str, Match]) -> list[str]:
        return [name for name in matches if name not in picked]

    def pick_the_best_of(matches: dict[str, Match]) -> None:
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


def fit(
    folder: Folder,
    given: str,
    likes: Sequence[str] = (),
    dislikes: Sequence[str] = (),
) -> dict[str, list[Any]]:
    moments = _checked_moments(given)
    liked_looks = _checked_looks(likes, "--likes")
    disliked_looks = _checked_looks(dislikes, "--dislikes")
    seed = effects_menu.plan_seed(folder)
    shapes = _shapes_of_the_video(folder)
    entries = index()
    loved_names = effects_menu.liked(entries)
    unwanted = effects_menu.disliked(entries)

    def is_offered(name: str) -> bool:
        entry = entries[name]
        if name in unwanted or entry.shape not in (None, *shapes):
            return False
        is_a_small_addition = (
            entry.bold == HELPER
            and entry.kind == "effect"
            and "join" not in entry.places
        )
        return name in loved_names or (
            not disliked_looks & set(entry.looks)
            and (not is_a_small_addition or bool(liked_looks & set(entry.looks)))
        )

    offered = [name for name in sorted(entries) if is_offered(name)]
    random.Random(seed).shuffle(offered)
    seen = [_seen(folder, moment) for moment in moments]
    fitting = [
        {
            name: match
            for name in offered
            if (match := _match(entries[name], moment, what, liked_looks))
        }
        for moment, what in zip(moments, seen, strict=True)
    ]
    loved = {
        name: max(
            (matches[name] for matches in fitting if name in matches),
            key=lambda match: match.score,
        )
        for name in offered
        if name in loved_names and any(name in matches for matches in fitting)
    }

    def not_loved(kind: Kind, matches: dict[str, Match]) -> dict[str, Match]:
        return {
            name: match
            for name, match in matches.items()
            if name not in loved and entries[name].kind == kind
        }

    def looks_of(name: str) -> list[str]:
        return entries[name].looks

    def suggested(joins: bool) -> dict[str, Match]:
        others = [
            not_loved("effect", matches)
            for moment, matches in zip(moments, fitting, strict=True)
            if (moment.place == "join") == joins
        ]
        loved_here = sum(
            (match.moment.place == "join") == joins and entries[name].kind == "effect"
            for name, match in loved.items()
        )
        wanted = max(
            SHOWN_OF_A_KIND - loved_here,
            LEAST_OTHERS,
            SHOWN_FOR_A_MOMENT * len(others),
        )
        return _picked_in_turn(others, looks_of, wanted)

    def for_the_words(kind: Kind) -> dict[str, Match]:
        fitting_words = [not_loved(kind, matches) for matches in fitting]
        return _picked_in_turn(fitting_words, looks_of, SHOWN_OF_A_TEXT_KIND)

    transitions, effects = suggested(joins=True), suggested(joins=False)
    text_styles = for_the_words("text style")
    text_animations = for_the_words("text animation")
    ranked = dict(sorted(loved.items(), key=lambda each: -each[1].score))
    suggestions = [*transitions.values(), *effects.values()]
    weakest_score_at = [
        min((each.score for each in suggestions if each.moment is moment), default=0)
        for moment in moments
    ]

    def fits_as_well_at(name: str, own: Moment) -> list[str]:
        return [
            moment.at
            for moment, matches, weakest in zip(
                moments, fitting, weakest_score_at, strict=True
            )
            if moment is not own
            and name in matches
            and matches[name].score >= max(weakest, POINTS_FOR_A_NEED)
        ]

    def rows(matches: dict[str, Match]) -> list[dict[str, Any]]:
        return [
            _row(name, entries[name], match, len(shapes) > 1)
            for name, match in matches.items()
        ]

    def rows_with_other_moments(matches: dict[str, Match]) -> list[dict[str, Any]]:
        return [
            row | {"also_at": fits_as_well_at(row["name"], match.moment)}
            for row, match in zip(rows(matches), matches.values(), strict=True)
        ]

    def in_the_plans_order(matches: dict[str, Match]) -> dict[str, Match]:
        order = [id(moment) for moment in moments]
        return dict(
            sorted(matches.items(), key=lambda each: order.index(id(each[1].moment)))
        )

    found = {
        "loved": rows_with_other_moments(ranked) + effects_menu.saved_rows(),
        "transitions": rows_with_other_moments(in_the_plans_order(transitions)),
        "effects": rows_with_other_moments(in_the_plans_order(effects)),
        "text_styles": rows(in_the_plans_order(text_styles)),
        "text_animations": rows(in_the_plans_order(text_animations)),
    }
    served = {
        at
        for row in (*found["transitions"], *found["effects"])
        for at in (row["at"], *row["also_at"])
    }
    loved_effects = {name for name in loved if entries[name].kind == "effect"}
    return found | {
        "nothing_for": [
            moment.at
            for moment, matches in zip(moments, fitting, strict=True)
            if moment.at not in served and not loved_effects & matches.keys()
        ]
    }
