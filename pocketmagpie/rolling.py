import math
import random
import string
import unicodedata
from itertools import pairwise
from typing import Annotated, Literal

import regex
from pydantic import Field

from pocketmagpie.state import Seconds, State, UserError

DEFAULT_COUNT = 7
MOST_VALUES = 30
FEWEST_FRAMES_A_STEP = 1.5
LEAST_SOFT_LANDING_IN_MOVING_STEPS = 2
LEAST_BOUNCED_LANDING_IN_MOVING_STEPS = 3
SLACK = 1e-6
INVISIBLE = regex.compile(r"\p{Default_Ignorable_Code_Point}+")

ROLL_HELP = (
    "{through, count, pieces, way, each, rest, space, soft, start, land, bounce}: the "
    "pieces roll through other values until they land on their own. through "
    "(required): digits (every 0 to 9 rolls through random digits, the rest stands; "
    "piece letter), letters (every Latin letter rolls through random A to Z in its "
    "own case; piece letter) or a list of 1 to 30 texts, passed once in order, for "
    "piece word, line or all, such as a countdown. count: 1 to 30 (7) other values "
    "pass, with digits or letters. pieces: the numbers from 1 of the pieces that "
    "roll (all that can). way: down (default) or up. each: 0.03 to 3 s (0.08) from "
    "one value to the next. rest: 0 to 0.95 (0), the part of each that a value "
    "stands still; 0 rolls evenly, and words that must be read need 0.6 or more. "
    "space: 0 to 1 of size (0.25) between two values, which also sets the slot's "
    "height. soft: 0 to 0.5 of size (0.15), how softly the slot's top and bottom "
    "edges fade. start: empty (default) or first, what the slot holds before its "
    "turn: nothing, or the first value, from delay, which then also stands for "
    "rest of each, as every value does. land: 0.05 to 3 s (0.4) for the piece's "
    "own value to take its place. bounce: 0 to 0.5 (0), how far it passes "
    "its place, as a part of the step between two values; with several lines keep it "
    "at 0.1 or less. With rest, a rolling word's sentence is laid out anew for each "
    "value that stands; with rest 0 it keeps the widest value's room until the "
    "landing. Lines break as at rest, so pick size by the longest value. gap, times, "
    "order and delay count only the rolling pieces; the others stand from delay. Not "
    "with number, curve, fonts, one_at_a_time, reveal_in, in_time, trail, from_*, "
    "keyed spacing, tilt, depth, or a plate with a list."
)


class Roll(State):
    through: (
        Literal["digits", "letters"]
        | Annotated[list[str], Field(min_length=1, max_length=MOST_VALUES)]
    ) = Field(
        description="digits, letters, or the texts to pass through, in this order."
    )
    count: Annotated[int, Field(ge=1, le=MOST_VALUES)] | None = Field(
        default=None,
        exclude_if=lambda count: count is None,
        description="How many other values pass, with digits or letters. Left out, 7.",
    )
    pieces: Annotated[list[Annotated[int, Field(ge=1)]], Field(min_length=1)] | None = (
        Field(
            default=None,
            exclude_if=lambda pieces: pieces is None,
            description="Which pieces roll, counted from 1. Left out, all that can.",
        )
    )
    way: Literal["down", "up"] = Field(
        default="down", description="The way the values move."
    )
    each: float = Field(
        default=0.08, ge=0.03, le=3, description="Seconds from one value to the next."
    )
    rest: float = Field(
        default=0,
        ge=0,
        le=0.95,
        description="The part of each that a value stands still. 0 rolls evenly.",
    )
    space: float = Field(
        default=0.25, ge=0, le=1, description="Room between two values, part of size."
    )
    soft: float = Field(
        default=0.15,
        ge=0,
        le=0.5,
        description="How softly the slot's top and bottom edges fade, part of size.",
    )
    start: Literal["empty", "first"] = Field(
        default="empty",
        description="What the slot holds before its turn: nothing, or the first value.",
    )
    land: float = Field(
        default=0.4, ge=0.05, le=3, description="Seconds the last value takes."
    )
    bounce: float = Field(
        default=0,
        ge=0,
        le=0.5,
        description="How far the last value passes its place, part of a step.",
    )


def _values_passed(roll: Roll) -> int:
    if isinstance(roll.through, list):
        return len(roll.through)
    return roll.count or DEFAULT_COUNT


def _moving_seconds_a_step(roll: Roll) -> Seconds:
    return roll.each * (1 - roll.rest)


def _steps_before_landing(roll: Roll) -> int:
    return _values_passed(roll) - (1 if roll.start == "first" else 0)


def _seconds_the_first_value_waits(roll: Roll) -> Seconds:
    return roll.rest * roll.each if roll.start == "first" else 0


def rolling_seconds(roll: Roll) -> Seconds:
    return (
        _seconds_the_first_value_waits(roll)
        + _steps_before_landing(roll) * roll.each
        + roll.land
    )


def _shows_something(text: str) -> bool:
    return bool(INVISIBLE.sub("", text).strip())


def _latin_base(letter: str) -> str:
    return unicodedata.normalize("NFD", letter)[0]


def _can_roll(roll: Roll, text: str) -> bool:
    if roll.through == "digits":
        return len(text) == 1 and text in string.digits
    if roll.through == "letters":
        return _latin_base(text) in string.ascii_letters
    return _shows_something(text)


def rolling_pieces(roll: Roll, texts: list[str]) -> list[int]:
    if roll.pieces is not None:
        return sorted(number - 1 for number in roll.pieces)
    return [n for n, text in enumerate(texts) if _can_roll(roll, text)]


def _random_values(roll: Roll, text: str, chance: random.Random) -> list[str]:
    if roll.through == "digits":
        alphabet, end = string.digits, text
    else:
        end = _latin_base(text)
        alphabet = string.ascii_uppercase if end.isupper() else string.ascii_lowercase
    values: list[str] = []
    count = _values_passed(roll)
    for number in range(count):
        barred = values[-1:] + ([end] if number == count - 1 else [])
        left = [value for value in alphabet if value not in barred]
        # random() alone gives the same numbers in every Python version.
        values.append(left[int(chance.random() * len(left))])
    return values


def values_for(roll: Roll, texts: list[str], seed: int) -> list[list[str]]:
    chance = random.Random(seed)
    return [
        list(roll.through)
        if isinstance(roll.through, list)
        else _random_values(roll, texts[n], chance)
        for n in rolling_pieces(roll, texts)
    ]


def _refuse_bad_list(roll: Roll, values: list[str]) -> None:
    if roll.count is not None:
        raise UserError("A list is passed as it is. Fix: leave count out")
    for value in values:
        if not _shows_something(value):
            raise UserError("roll.through has an empty text. Fix: take it out")
        if "\n" in value:
            raise UserError(
                f"roll.through has a new line in {value!r}. Fix: one line each"
            )
    for value, following in pairwise(values):
        if value == following:
            raise UserError(
                f"roll.through has {value!r} twice in a row, which would not move. "
                "Fix: take one out"
            )


def _refuse_bad_pieces(roll: Roll, texts: list[str]) -> None:
    named = roll.pieces or []
    for number in named:
        if number > len(texts):
            raise UserError(f"There is no piece {number}: the text has {len(texts)}")
        if named.count(number) > 1:
            raise UserError(f"roll.pieces has {number} twice. Fix: list it once")
        if not _can_roll(roll, texts[number - 1]):
            raise UserError(
                f"Piece {number}, {texts[number - 1]!r}, can't roll through "
                f"{roll.through}. Fix: leave it out of roll.pieces"
            )
    rolling = rolling_pieces(roll, texts)
    if not rolling:
        raise UserError(
            "Nothing in the words can roll. Fix: digits need a number in the words, "
            "letters need Latin letters"
        )
    if isinstance(roll.through, list):
        for n in rolling:
            if roll.through[-1] == texts[n]:
                raise UserError(
                    f"roll.through ends with {texts[n]!r}, which is already the text "
                    "it lands on. Fix: take it out of the list"
                )


def _rounded_up(seconds: Seconds) -> str:
    return f"{math.ceil(seconds * 100 - SLACK) / 100:.2f}"


def _refuse_a_landing_that_jumps(roll: Roll) -> None:
    if roll.rest > 0 or _steps_before_landing(roll) == 0:
        return
    least = _moving_seconds_a_step(roll) * (
        LEAST_BOUNCED_LANDING_IN_MOVING_STEPS * (1 + roll.bounce)
        if roll.bounce
        else LEAST_SOFT_LANDING_IN_MOVING_STEPS
    )
    if roll.land < least - SLACK:
        raise UserError(
            f"roll.land is too short to join the rolling without a jump. Fix: land "
            f"at least {_rounded_up(least)} s, or a shorter each"
        )


def refuse_bad_roll(roll: Roll, piece: str, texts: list[str]) -> None:
    if isinstance(roll.through, list):
        _refuse_bad_list(roll, roll.through)
    elif piece != "letter":
        raise UserError(f"roll.through {roll.through} needs piece letter")
    _refuse_bad_pieces(roll, texts)
    _refuse_a_landing_that_jumps(roll)


def refuse_flicker(roll: Roll, fps: float) -> None:
    if _steps_before_landing(roll) == 0:
        return
    if _moving_seconds_a_step(roll) * fps < FEWEST_FRAMES_A_STEP - SLACK:
        least = FEWEST_FRAMES_A_STEP / fps / (1 - roll.rest)
        raise UserError(
            f"A value would move for under {FEWEST_FRAMES_A_STEP} frames and "
            f"flicker. Fix: each at least {_rounded_up(least)} s, or a smaller rest"
        )
