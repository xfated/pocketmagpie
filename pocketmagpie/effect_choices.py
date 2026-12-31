import difflib
import re
from collections.abc import Sequence
from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from pocketmagpie import effect_recipes
from pocketmagpie.effect_recipes import WHOLE_EFFECT, EarlierName, Variant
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
    only_rules_out: bool = Field(default=False, exclude=True)


class EffectChoices(State):
    choices: list[EffectChoice] = Field(default_factory=list)


def _path() -> Path:
    return config_path().with_name("effect-choices.json")


def as_kept() -> list[EffectChoice]:
    return EffectChoices.load(_path()).choices if _path().exists() else []


def every() -> list[EffectChoice]:
    return _under_todays_names(as_kept())


def for_video(video_types: Sequence[str]) -> list[EffectChoice]:
    given = checked_video_types(video_types)
    return _under_todays_names(
        [
            each.model_copy(update={"video_types": []})
            for each in as_kept()
            if holds_for(each, given)
        ]
    )


def _under_todays_names(kept: Sequence[EffectChoice]) -> list[EffectChoice]:
    earlier = _earlier_names()
    together: dict[str, list[tuple[Variant, EffectChoice]]] = {}
    for each in kept:
        name, variant = _todays(each.effect, earlier)
        together.setdefault(name_key(name), []).append((variant, each))
    listed = {name_key(name): name for name in effect_recipes.recipes()}
    variants_of: dict[str, set[Variant]] = {}
    for now, variant in effect_recipes.earlier_names().values():
        variants_of.setdefault(now, set()).add(variant)
    return [
        _as_one(
            name := listed.get(key, answers[-1][1].effect),
            answers,
            variants_of.get(name, set()),
        )
        for key, answers in together.items()
    ]


def _earlier_names() -> dict[str, EarlierName]:
    saved = {name_key(row["name"]) for row in effect_recipes.saved_rows()}
    return {
        name_key(name): meant
        for name, meant in effect_recipes.earlier_names().items()
        if name_key(name) not in saved
    }


def _todays(name: str, earlier: dict[str, EarlierName]) -> EarlierName:
    return earlier.get(name_key(name), EarlierName(name, WHOLE_EFFECT))


def _as_one(
    name: str,
    answers: Sequence[tuple[Variant, EffectChoice]],
    all_variants: set[Variant],
) -> EffectChoice:
    asked = {variant for variant, _ in answers}
    _, newest = answers[-1]
    if asked == {WHOLE_EFFECT}:
        return newest.model_copy(update={"effect": name})
    choices = {each.choice for _, each in answers}
    kinds = [each.video_types for _, each in answers]
    is_alike_in_kinds = all(each == kinds[0] for each in kinds)
    is_disliked = (
        choices == {"disliked"}
        and is_alike_in_kinds
        and (WHOLE_EFFECT in asked or asked == all_variants)
    )
    is_unanimous = is_disliked or choices == {"liked"}
    return EffectChoice(
        effect=name,
        choice=newest.choice if is_unanimous else "sometimes",
        condition=""
        if is_disliked
        else _condition_of_the_variants(answers, names_kinds=not is_alike_in_kinds),
        video_types=sorted({kind for each in kinds for kind in each})
        if all(kinds)
        else [],
        guide=next((each.guide for _, each in reversed(answers) if each.guide), ""),
        only_rules_out=choices == {"disliked"},
    )


def _condition_of_the_variants(
    answers: Sequence[tuple[Variant, EffectChoice]], *, names_kinds: bool
) -> str:
    def limits(each: EffectChoice) -> str:
        kinds = f"in {', '.join(each.video_types)}" if each.video_types else ""
        said = [each.condition, kinds if names_kinds else ""]
        return f" ({'; '.join(filter(None, said))})" if any(said) else ""

    def said(*wanted: Answer) -> str:
        return ", ".join(
            (variant or "otherwise") + limits(each)
            for variant, each in answers
            if each.choice in wanted
        )

    liked, disliked = said("liked", "sometimes"), said("disliked")
    return ". ".join(
        f"{verdict}: {variants}"
        for verdict, variants in (("They like", liked), ("Not", disliked))
        if variants
    )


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


def _names_in_the_skill() -> list[str]:
    return [*effect_recipes.earlier_names(), *effect_recipes.recipes()]


def _known_names() -> dict[str, str]:
    saved = [row["name"] for row in effect_recipes.saved_rows()]
    return {name_key(name): name for name in [*_names_in_the_skill(), *saved]}


def _unknown(names: Sequence[str], known: dict[str, str]) -> UserError:
    said = []
    for name in names:
        close = difflib.get_close_matches(name_key(name), known)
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
    if not is_own_name and (unknown := [n for n in given if name_key(n) not in known]):
        raise _unknown(unknown, known)
    by_key = {name_key(name): known.get(name_key(name), name) for name in given}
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
    listed = set(map(name_key, _names_in_the_skill()))
    if not is_own_name or any(name_key(name) in listed for name in names):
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
        is_own = name_key(each.effect) not in known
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
        by_key = {name_key(each.effect): each for each in as_kept()}
        made = [
            EffectChoice(
                effect=name,
                choice=answer,
                condition=kept_condition,
                video_types=kinds,
                guide=kept_guide
                or (old.guide if (old := by_key.get(name_key(name))) else ""),
            )
            for name in given
        ]
        _refuse_without_guide(made)
        earlier = _earlier_names()
        by_key = {
            key: old
            for key, old in by_key.items()
            if not any(_covers(name, old.effect, earlier) for name in given)
        } | {name_key(each.effect): each for each in made}
        if len(by_key) > MAX_CHOICES:
            raise UserError(
                f"At most {MAX_CHOICES} effects can be kept. Fix: forget some with "
                "pmag effect-choice forget"
            )
        EffectChoices(choices=list(by_key.values())).save(_path())
    return made


def holds_more_than_a_tick(each: EffectChoice) -> bool:
    return bool(each.condition or each.video_types or each.guide)


def tap(
    name: str,
    answer: Literal["liked", "disliked", "none"],
    recording: AbstractContextManager[None] | None = None,
) -> bool:
    listed = {name_key(each): each for each in effect_recipes.recipes()}
    if name_key(name) not in listed:
        raise _unknown([name], listed)
    given = listed[name_key(name)]
    with locked(_path().with_suffix(".lock")):
        found = next((each for each in every() if each.effect == given), None)
        if found is not None and holds_more_than_a_tick(found):
            return False
        if answer == "none" and found is None:
            return True
        with recording or nullcontext():
            if answer == "none":
                forget(given)
            else:
                choose([given], answer)
    return True


def _covers(name: str, kept_name: str, earlier: dict[str, EarlierName]) -> bool:
    now, variant = _todays(name, earlier)
    kept_now, kept_variant = _todays(kept_name, earlier)
    return name_key(now) == name_key(kept_now) and variant in (
        WHOLE_EFFECT,
        kept_variant,
    )


def forget(name: str) -> str:
    with locked(_path().with_suffix(".lock")):
        kept, earlier = as_kept(), _earlier_names()
        gone = [each for each in kept if _covers(name, each.effect, earlier)]
        if not gone:
            raise UserError(
                "Nothing is kept for that effect. Fix: pmag effect-choice list"
            )
        EffectChoices(choices=[each for each in kept if each not in gone]).save(_path())
    same = [each.effect for each in gone if name_key(each.effect) == name_key(name)]
    return same[0] if same else _todays(gone[0].effect, earlier).now


def row(each: EffectChoice) -> dict[str, Any]:
    return each.model_dump(mode="json")
