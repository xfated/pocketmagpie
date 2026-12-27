import difflib
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from pocketmagpie import effect_recipes
from pocketmagpie.notes import checked_text
from pocketmagpie.state import State, UserError, config_path, locked
from pocketmagpie.taste import checked_video_types, type_set

NAME_LENGTH = 60
CONDITION_LENGTH = 200
GUIDE_LENGTH = 1500
MAX_CHOICES = 300

Answer = Literal["liked", "sometimes", "disliked"]


class EffectChoice(State):
    effect: str
    choice: Answer
    condition: str = Field(default="", exclude_if=lambda condition: not condition)
    video_types: list[str] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )
    guide: str = Field(default="", exclude_if=lambda guide: not guide)


class EffectChoices(State):
    choices: list[EffectChoice] = Field(default_factory=list)


def _path() -> Path:
    return config_path().with_name("effect-choices.json")


def every() -> list[EffectChoice]:
    return EffectChoices.load(_path()).choices if _path().exists() else []


def for_video(video_types: Sequence[str]) -> list[EffectChoice]:
    given = checked_video_types(video_types)
    return [each for each in every() if holds_for(each, given)]


def holds_for(each: EffectChoice, video_types: Sequence[str]) -> bool:
    given = type_set(list(video_types))
    return not each.video_types or bool(given & type_set(each.video_types))


def for_saved_part(
    name: str, about: str, choices: Sequence[EffectChoice]
) -> EffectChoice | None:
    by_name = {name_key(each.effect): each for each in choices}
    by_text = {
        name_key(text): each
        for each in choices
        for text in (each.effect, each.guide)
        if text
    }
    return by_name.get(name_key(name)) or by_text.get(name_key(about))


def answer_about(
    name: str, about: str, choices: Sequence[EffectChoice]
) -> dict[str, Any]:
    found = for_saved_part(name, about, choices)
    if found is None:
        return {}
    return found.model_dump(mode="json", include={"choice", "condition", "video_types"})


def name_key(name: str) -> str:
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


def _checked_condition(answer: Answer, condition: str) -> str:
    kept = checked_text(condition, CONDITION_LENGTH, "A condition")
    if answer == "sometimes" and not kept:
        raise UserError(
            "An effect that is only liked sometimes needs to say when. Fix: add "
            '--condition, such as "Only on places, never on people"'
        )
    return kept


def _checked_guide(guide: str, names: Sequence[str], is_own_name: bool) -> str:
    filled = "\n".join(line.rstrip() for line in guide.splitlines() if line.strip())
    kept = checked_text(filled, GUIDE_LENGTH, "A guide", lines=True)
    if not kept:
        return kept
    listed = {name.casefold() for name in effect_recipes.recipes()}
    if not is_own_name or any(name.casefold() in listed for name in names):
        raise UserError(
            "A guide is only for an effect that isn't in the effects skill. Fix: give "
            "it with --own-name and a name of its own, or leave it out"
        )
    if len(names) > 1:
        raise UserError("A guide is for one effect. Fix: name one with --guide")
    return kept


def _refuse_without_guide(made: Sequence[EffectChoice]) -> None:
    known = _known_names()
    for each in made:
        is_own = each.effect.casefold() not in known
        if is_own and each.choice != "disliked" and not each.guide:
            raise UserError(
                f"{each.effect} isn't in the effects skill, so it needs a guide to make "
                "it again. Fix: add --guide with the idea, when it works, the steps and "
                "what to adapt"
            )


def choose(
    names: Sequence[str],
    answer: Answer,
    video_types: Sequence[str] = (),
    condition: str = "",
    guide: str = "",
    *,
    is_own_name: bool = False,
) -> list[EffectChoice]:
    kinds = checked_video_types(video_types)
    kept_condition = _checked_condition(answer, condition)
    given = _named(names, is_own_name)
    kept_guide = _checked_guide(guide, given, is_own_name)
    with locked(_path().with_suffix(".lock")):
        by_key = {each.effect.casefold(): each for each in every()}
        made = [
            EffectChoice(
                effect=name,
                choice=answer,
                condition=kept_condition,
                video_types=kinds,
                guide=kept_guide
                or (old.guide if (old := by_key.get(name.casefold())) else ""),
            )
            for name in given
        ]
        _refuse_without_guide(made)
        by_key |= {each.effect.casefold(): each for each in made}
        if len(by_key) > MAX_CHOICES:
            raise UserError(
                f"At most {MAX_CHOICES} effects can be kept. Fix: forget some with "
                "pmag effect-choice forget"
            )
        EffectChoices(choices=list(by_key.values())).save(_path())
    return made


def forget(name: str) -> str:
    with locked(_path().with_suffix(".lock")):
        kept = every()
        gone = [each for each in kept if each.effect.casefold() == name.casefold()]
        if not gone:
            raise UserError(
                "Nothing is kept for that effect. Fix: pmag effect-choice list"
            )
        EffectChoices(choices=[each for each in kept if each not in gone]).save(_path())
    return gone[0].effect


def row(each: EffectChoice) -> dict[str, Any]:
    return each.model_dump(mode="json")
