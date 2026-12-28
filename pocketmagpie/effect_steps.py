import difflib
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError
from pydantic_core import ErrorDetails

from pocketmagpie import effect_recipes, effects_fit
from pocketmagpie.reference_parts import Step, checked_words
from pocketmagpie.state import Seconds, UserError

MOST_STEPS = 20
ON_LENGTH = 80
STEPS = TypeAdapter(Annotated[list[Step], Field(max_length=MOST_STEPS)])
EXAMPLE = (
    '[{"effect": "Whip", "on": "the whole picture", "from": 2.4, "to": 2.8, '
    '"job": "hit"}]'
)


def _to_the_millisecond(time: Seconds) -> Seconds:
    return round(time, 3)


def _known_effect(given: str, place: str) -> str:
    earlier = effect_recipes.earlier_names().items()
    names = {name.casefold(): meant.now for name, meant in earlier}
    names |= {name.casefold(): name for name in effects_fit.index()}
    if name := names.get(given.casefold()):
        return name
    close = difflib.get_close_matches(given.casefold(), names)
    nearest = ", ".join(dict.fromkeys(names[each] for each in close))
    closest = f" Closest: {nearest}." if nearest else ""
    raise UserError(
        f"{place}: the effects skill has no effect of that name.{closest} Fix: use a "
        "name from that skill, or leave effect out for a rest or a plain cut"
    )


def _problem(error: ErrorDetails) -> str:
    match error["loc"]:
        case ():
            place = "steps"
        case (number,):
            place = f"steps: {int(number) + 1}"
        case (number, field, *_):
            # The activity log keeps this message, so an unknown field isn't echoed.
            unknown = error["type"] == "extra_forbidden"
            shown = "a field that steps don't have" if unknown else field
            place = f"steps: {int(number) + 1}: {shown}"
    return f"{place}: {error['msg']}"


def _parsed_steps(given: str) -> list[Step]:
    try:
        return STEPS.validate_json(given)
    except ValidationError as error:
        raise UserError(
            f"{'; '.join(_problem(each) for each in error.errors())}. Fix: give a list "
            f"such as {EXAMPLE}. job is announce, hit, rest or hand_over"
        ) from None


def _checked_step(step: Step, place: str, start: Seconds, end: Seconds) -> Step:
    first, last = _to_the_millisecond(step.from_), _to_the_millisecond(step.to)
    if not last > first:
        raise UserError(f"{place}: to must be after from. Fix: give a later to")
    if first < _to_the_millisecond(start) or last > _to_the_millisecond(end):
        raise UserError(
            f"{place}: {first:g} to {last:g} s is outside --start to --end, "
            f"{start:g} to {end:g} s. Fix: change from and to, which are seconds into "
            "the reference, or change --start and --end"
        )
    effect = None if step.effect is None else _known_effect(step.effect, place)
    on = checked_words(step.on, ON_LENGTH, f"{place}: on", "say what it acts on")
    return step.model_copy(
        update={"effect": effect, "on": on, "from_": first, "to": last}
    )


def _main_hit(steps: list[Step]) -> Seconds:
    hits = [step.from_ for step in steps if step.job == "hit"]
    if not hits:
        raise UserError(
            "No step has the job hit. Fix: give the main hit's step job hit"
        )
    return min(hits)


def checked_steps(given: str, start: Seconds, end: Seconds) -> list[Step]:
    steps = [
        _checked_step(step, f"steps: {number}", start, end)
        for number, step in enumerate(_parsed_steps(given), 1)
    ]
    hit = _main_hit(steps)
    return [
        step.model_copy(
            update={
                "from_": _to_the_millisecond(step.from_ - hit),
                "to": _to_the_millisecond(step.to - hit),
            }
        )
        for step in steps
    ]
