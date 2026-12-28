import difflib
from typing import Annotated

from pydantic import Field, TypeAdapter, ValidationError

from pocketmagpie import effects_fit
from pocketmagpie.edit import wrong_fields
from pocketmagpie.reference_parts import Step, checked_words
from pocketmagpie.state import Seconds, UserError

MOST_STEPS = 20
ON_LENGTH = 80
ROUNDING_ERROR: Seconds = 1e-6
STEPS = TypeAdapter(Annotated[list[Step], Field(max_length=MOST_STEPS)])
EXAMPLE = (
    '[{"effect": "Whip", "on": "the whole picture", "from": 2.4, "to": 2.8, '
    '"job": "hit"}]'
)


def effect_name(given: str) -> str | None:
    return {name.casefold(): name for name in effects_fit.index()}.get(given.casefold())


def _known_effect(given: str) -> str:
    if name := effect_name(given):
        return name
    names = {name.casefold(): name for name in effects_fit.index()}
    close = difflib.get_close_matches(given.casefold(), names)
    nearest = f" Closest: {', '.join(names[each] for each in close)}." if close else ""
    raise UserError(
        f"There is no effect called {given}.{nearest} Fix: use a name from the "
        "effects skill, or leave effect out for a rest or a plain cut"
    )


def _read(given: str) -> list[Step]:
    try:
        return STEPS.validate_json(given)
    except ValidationError as error:
        raise UserError(
            f"{'; '.join(wrong_fields(error, ['steps']))}. Fix: give a list such as "
            f"{EXAMPLE}. job is announce, hit, rest or hand_over"
        ) from None


def _checked(step: Step, place: str, start: Seconds, end: Seconds) -> Step:
    if not step.to > step.from_:
        raise UserError(f"{place}: to must be after from. Fix: give a later to")
    if step.from_ < start - ROUNDING_ERROR or step.to > end + ROUNDING_ERROR:
        raise UserError(
            f"{place}: {step.from_:g} to {step.to:g} s is outside --start to --end. "
            "Fix: give from and to as seconds into the reference, inside that stretch"
        )
    return step.model_copy(
        update={
            "effect": None if step.effect is None else _known_effect(step.effect),
            "on": checked_words(
                step.on, ON_LENGTH, f"{place}: on", "say what it acts on"
            ),
        }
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
        _checked(step, f"steps: {number}", start, end)
        for number, step in enumerate(_read(given), 1)
    ]
    hit = _main_hit(steps)
    return [
        step.model_copy(
            update={"from_": round(step.from_ - hit, 3), "to": round(step.to - hit, 3)}
        )
        for step in steps
    ]
