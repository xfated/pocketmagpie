import difflib
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import Field

from pocketmagpie import effect_recipes
from pocketmagpie.notes import checked_text
from pocketmagpie.state import State, UserError, config_path, locked
from pocketmagpie.taste import checked_video_types, type_set

NAME_LENGTH = 60
ABOUT_LENGTH = 200
MAX_CHOICES = 300


class EffectChoice(State):
    effect: str
    is_liked: bool
    video_types: list[str] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )
    about: str = Field(default="", exclude_if=lambda about: not about)


class EffectChoices(State):
    choices: list[EffectChoice] = Field(default_factory=list)


def _path() -> Path:
    return config_path().with_name("effect-choices.json")


def every() -> list[EffectChoice]:
    return EffectChoices.load(_path()).choices if _path().exists() else []


def for_video(video_types: Sequence[str]) -> list[EffectChoice]:
    given = type_set(checked_video_types(video_types))
    return [
        each
        for each in every()
        if not each.video_types or given & type_set(each.video_types)
    ]


def part_key(name: str) -> str:
    return " ".join(re.split(r"[\s_-]+", name.casefold()))


def _known_names() -> dict[str, str]:
    names = [
        *effect_recipes.recipes(),
        *(row["name"] for row in effect_recipes.saved_rows()),
    ]
    return {name.casefold(): name for name in names}


def _unknown(names: Sequence[str], known: dict[str, str]) -> UserError:
    said = []
    for name in names:
        close = difflib.get_close_matches(name.casefold(), known)
        nearest = ", ".join(known[each] for each in close)
        said.append(
            f"There is no effect called {name}."
            + (f" Closest: {nearest}." if nearest else "")
        )
    return UserError(
        f"{' '.join(said)} Fix: use a name from the effects skill, or add --own-name "
        "for an effect that isn't in it"
    )


def _named(names: Sequence[str], is_own_name: bool) -> list[str]:
    known = _known_names()
    given = [
        checked_text(name, NAME_LENGTH, "An effect name", minimum=1) for name in names
    ]
    if not is_own_name and (unknown := [n for n in given if n.casefold() not in known]):
        raise _unknown(unknown, known)
    by_key = {name.casefold(): known.get(name.casefold(), name) for name in given}
    return list(by_key.values())


def choose(
    names: Sequence[str],
    is_liked: bool,
    video_types: Sequence[str] = (),
    about: str = "",
    *,
    is_own_name: bool = False,
) -> list[EffectChoice]:
    kinds = checked_video_types(video_types)
    kept_about = checked_text(about, ABOUT_LENGTH, "About")
    made = [
        EffectChoice(
            effect=name, is_liked=is_liked, video_types=kinds, about=kept_about
        )
        for name in _named(names, is_own_name)
    ]
    with locked(_path().with_suffix(".lock")):
        by_key = {each.effect.casefold(): each for each in every()}
        by_key |= {each.effect.casefold(): each for each in made}
        if len(by_key) > MAX_CHOICES:
            raise UserError(
                f"At most {MAX_CHOICES} effects can be liked or disliked. Fix: forget "
                "some with pmag effect-choice forget"
            )
        EffectChoices(choices=list(by_key.values())).save(_path())
    return made


def forget(name: str) -> str:
    with locked(_path().with_suffix(".lock")):
        kept = every()
        gone = [each for each in kept if each.effect.casefold() == name.casefold()]
        if not gone:
            raise UserError(
                "No like or dislike is kept for that effect. Fix: pmag effect-choice "
                "list"
            )
        EffectChoices(choices=[each for each in kept if each not in gone]).save(_path())
    return gone[0].effect


def row(each: EffectChoice) -> dict[str, Any]:
    return each.model_dump(mode="json")
