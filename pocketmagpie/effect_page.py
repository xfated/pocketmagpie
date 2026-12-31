from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import date
from typing import Any, Literal, get_args

from pydantic import Field
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from pocketmagpie import (
    effect_choices,
    effect_examples,
    effect_recipes,
    effects_fit,
    techniques,
)
from pocketmagpie.cli import logged
from pocketmagpie.effect_choices import Answer, EffectChoice, name_key
from pocketmagpie.effects_fit import Entry, Transition
from pocketmagpie.state import State, UserError, recorded
from pocketmagpie.taste import VIDEO_TYPES, type_set

# As kindOf in the website's pinned-effects.ts and kindsOf in its effect-gallery-listed.ts.
KINDS = ("transition", "effect", "look", "text")
SEVERAL_TRANSITIONS = "several"
TRANSITION_TYPES = (*get_args(Transition), SEVERAL_TRANSITIONS)
VERBS: dict[Answer, str] = {
    "liked": "like",
    "sometimes": "sometimes",
    "disliked": "dislike",
}

Post = Callable[[str, type[Any], Callable[[Any], dict[str, Any]]], Route]


def routes(post: Post) -> list[Route]:
    return [
        Route("/api/effects/list", _list),
        Route("/api/effects", _answers),
        post("/api/effects/tap", Tapped, _tap),
        post("/api/effects/answer", Answered, _answer),
        post("/api/effects/forget", Forgotten, _forget),
        post("/api/effects/retry", Retried, _retry),
        Route("/effect-example/{file}", _example),
    ]


def _is_transition(name: str, entries: dict[str, Entry]) -> bool:
    entry = entries.get(name)
    if entry is None:
        return False
    return bool(entry.transition) or (
        bool(entry.parts) and all(_is_transition(each, entries) for each in entry.parts)
    )


def _kind(entry: Entry) -> str:
    if entry.kind != "effect":
        return "text"
    if "join" in entry.places:
        return "transition"
    return "look" if "stretch" in entry.places else "effect"


def _grouping(name: str, entries: dict[str, Entry]) -> dict[str, Any]:
    entry = entries[name]
    kind = _kind(entry)
    types = []
    if _is_transition(name, entries):
        types = [
            each
            for each in TRANSITION_TYPES
            if each == entry.transition or (each == SEVERAL_TRANSITIONS and entry.form)
        ]
    also = {"transition"} if types else set()
    if kind == "transition" and "moment" in entry.places:
        also.add("effect")
    return {
        "kind": kind,
        "kinds": [each for each in KINDS if each == kind or each in also],
        "transition_types": types,
    }


def _urls(files: effect_examples.Files) -> dict[str, str]:
    return {
        "video": f"/effect-example/{files.video}",
        "still": f"/effect-example/{files.still}",
    }


def _example_facts(name: str, today: date) -> dict[str, Any]:
    example = effect_examples.examples().get(name)
    if example is None:
        return {"is_new": False, "example": None, "ways": []}
    ways = [
        {"name": way.name, "is_new": effect_examples.is_new(way.added, today)}
        | _urls(effect_examples.files(name, way.name))
        for way in example.ways
    ]
    return {
        "is_new": effect_examples.is_new(example.added, today)
        or any(way["is_new"] for way in ways),
        "example": _urls(effect_examples.files(name)),
        "ways": ways,
    }


def _listed() -> list[dict[str, Any]]:
    entries = effects_fit.index()
    earlier = effect_recipes.earlier_names().items()
    today = date.today()
    rows = []
    for name in dict.fromkeys([*effect_examples.examples(), *entries]):
        entry = entries[name]
        facts = entry.model_dump(
            mode="json",
            include={
                "plain",
                "form",
                "parts",
                "looks",
                "moves",
                "suits",
                "wrong_on",
                "not_because",
            },
        )
        rows.append(
            {"name": name}
            | facts
            | _grouping(name, entries)
            | {
                "earlier": [
                    {"name": old, "variant": meant.variant}
                    for old, meant in earlier
                    if meant.now == name and old != name
                ]
            }
            | _example_facts(name, today)
        )
    return sorted(rows, key=lambda row: not row["is_new"])


def _list(request: Request) -> Response:
    return JSONResponse({"effects": _listed()})


def _looks(choices: Sequence[EffectChoice]) -> dict[str, str]:
    found: dict[str, str] = {}
    if not choices:
        return found
    with suppress(UserError):
        for look in techniques.every():
            answer = effect_choices.for_saved_part(look.name, look.about, choices)
            if answer:
                found.setdefault(answer.effect, look.name)
    return found


def _video_types() -> list[str]:
    kept = [kind for each in effect_choices.as_kept() for kind in each.video_types]
    by_key: dict[str, str] = {}
    for kind in [*VIDEO_TYPES, *kept]:
        by_key.setdefault(kind.casefold(), kind)
    return list(by_key.values())


def _answers(request: Request) -> Response:
    choices = effect_choices.every()
    listed = set(map(name_key, effect_recipes.recipes()))
    looks = _looks(choices)
    rows = [
        {
            "effect": each.effect,
            "choice": each.choice,
            "condition": each.condition,
            "video_types": each.video_types,
            "guide": each.guide,
            "is_own": name_key(each.effect) not in listed,
            "only_rules_out": each.only_rules_out,
            "holds_more": effect_choices.holds_more_than_a_tick(each),
            "look": looks.get(each.effect),
        }
        for each in choices
    ]
    return JSONResponse({"answers": rows, "video_types": _video_types()})


def _has_answer(name: str) -> bool:
    return name_key(name) in {name_key(each.effect) for each in effect_choices.every()}


def _command(verb: str, name: str, *options: str) -> str:
    return logged(["effect-choice", verb, *options, "--", name])


class Tapped(State):
    effect: str
    choice: Literal["liked", "disliked", "none"]


def _tap(asked: Tapped) -> dict[str, Any]:
    verb = "forget" if asked.choice == "none" else VERBS[asked.choice]
    recording = recorded(_command(verb, asked.effect))
    return {"saved": effect_choices.tap(asked.effect, asked.choice, recording)}


class Answered(State):
    effect: str
    choice: Answer
    condition: str = ""
    video_types: list[str] = Field(default_factory=list)
    guide: str = ""


def _answer(asked: Answered) -> dict[str, Any]:
    is_every_video = type_set(list(VIDEO_TYPES)) <= type_set(asked.video_types)
    kinds = [] if is_every_video else asked.video_types
    is_answered = _has_answer(asked.effect)
    options = ["--condition", asked.condition] if asked.condition else []
    options += [word for kind in kinds for word in ("--video-type", kind)]
    options += ["--guide", asked.guide] if asked.guide else []
    with recorded(_command(VERBS[asked.choice], asked.effect, *options)):
        effect_choices.choose(
            [asked.effect],
            asked.choice,
            kinds,
            asked.condition,
            asked.guide,
            is_own_name=is_answered,
        )
    return {}


class Forgotten(State):
    effect: str


def _forget(asked: Forgotten) -> dict[str, Any]:
    if _has_answer(asked.effect):
        with recorded(_command("forget", asked.effect)):
            effect_choices.forget(asked.effect)
    return {}


class Retried(State):
    pass


def _retry(asked: Retried) -> dict[str, Any]:
    effect_examples.try_again_now()
    return {}


def _example(request: Request) -> Response:
    file = request.path_params["file"]
    if file not in effect_examples.pins():
        raise HTTPException(404)
    try:
        return FileResponse(effect_examples.kept(file))
    except effect_examples.Unreachable as error:
        raise HTTPException(503, str(error)) from None
