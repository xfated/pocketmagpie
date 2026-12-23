import re
from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple, get_args

from pydantic import AwareDatetime, Field

from pocketmagpie.notes import checked_text
from pocketmagpie.state import State, UserError, actor, config_path, locked

TASTE_LENGTH = 300
MAX_TASTES = 100

Kind = Literal["like", "dislike", "habit"]
KINDS: tuple[Kind, ...] = get_args(Kind)


Topic = Literal["story", "pacing", "shots", "text", "sound", "look", "effects", "other"]
TOPICS: tuple[Topic, ...] = get_args(Topic)
SOURCE_LENGTH = 120
ABOUT_LENGTH = 400
QUESTION_LENGTH = 200
MAX_GUESSES = 10


class Taste(State):
    id: str
    kind: Kind
    text: str
    actor: str
    at: AwareDatetime
    topic: Topic = "other"
    source: str | None = None
    said_at: AwareDatetime | None = None
    changed_at: AwareDatetime | None = None
    changed_by: str | None = None


class Guess(State):
    id: str
    question: str
    kind: Kind
    topic: Topic
    text: str


class Tastes(State):
    next_number: int = 1
    tastes: list[Taste] = Field(default_factory=list)
    replaced: dict[str, str] = Field(default_factory=dict)
    removed: dict[str, AwareDatetime] = Field(default_factory=dict)
    about: str = Field(default="", exclude_if=lambda about: not about)
    next_guess: int = Field(default=1, exclude_if=lambda number: number == 1)
    unsure: list[Guess] = Field(default_factory=list, exclude_if=lambda all_: not all_)
    dropped: list[str] = Field(default_factory=list, exclude_if=lambda all_: not all_)


class Added(NamedTuple):
    made: Taste
    replaced: list[str]
    same_topic: list[Taste]


def _path() -> Path:
    return config_path().with_name("taste.json")


def _saved() -> Tastes:
    return Tastes.load(_path()) if _path().exists() else Tastes()


def _lock() -> AbstractContextManager[None]:
    return locked(_path().with_suffix(".lock"))


def _checked_choices[Choice: str](
    values: Sequence[str], known: tuple[Choice, ...], message: str
) -> list[Choice]:
    checked: list[Choice] = []
    for value in values:
        match = next((each for each in known if each == value), None)
        if match is None:
            raise UserError(message)
        checked.append(match)
    return checked


def _checked_kinds(kinds: Sequence[str]) -> list[Kind]:
    message = f"Taste is one of {', '.join(KINDS)}. Fix: pick one with --kind"
    return _checked_choices(kinds, KINDS, message)


def _checked_topics(topics: Sequence[str]) -> list[Topic]:
    message = f"Taste topic is one of {', '.join(TOPICS)}. Fix: pick one with --topic"
    return _checked_choices(topics, TOPICS, message)


def _one_kind(kind: str) -> Kind:
    return _checked_kinds([kind])[0]


def _one_topic(topic: str) -> Topic:
    return _checked_topics([topic])[0]


def _checked_source(source: str | None) -> str | None:
    if source is None:
        return None
    return checked_text(source, SOURCE_LENGTH, "A source", minimum=1)


def _unknown(id: str) -> UserError:
    what = f"taste note {id}" if re.fullmatch(r"t\d+", id) else "such note"
    return UserError(f"There is no {what}. Fix: pmag taste list")


def _found(saved: Tastes, id: str) -> Taste:
    for each in saved.tastes:
        if each.id == id:
            return each
    raise _unknown(id)


def _next_number(saved: Tastes) -> int:
    numbers = [int(each.id[1:]) for each in saved.tastes]
    return max([saved.next_number - 1, *numbers]) + 1


def _other_with_text(saved: Tastes, text: str, leaving: set[str]) -> Taste | None:
    return next(
        (
            each
            for each in saved.tastes
            if each.id not in leaving and each.text.casefold() == text.casefold()
        ),
        None,
    )


def _opposite(same: Taste, kind: Kind) -> UserError:
    return UserError(
        f"{same.id} already says the opposite ({same.kind}). Fix: pmag taste edit "
        f"{same.id} --kind {kind}, or add with --replaces {same.id}"
    )


def _point_replaced(saved: Tastes, gone: list[str], new_id: str) -> None:
    saved.replaced = {
        old: new_id if new in gone else new for old, new in saved.replaced.items()
    } | {id: new_id for id in gone}


def add_taste(
    kind: str,
    text: str,
    topic: str,
    source: str | None = None,
    replaces: Sequence[str] = (),
) -> Added:
    checked_kind = _one_kind(kind)
    checked_topic = _one_topic(topic)
    kept = checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    checked_source = _checked_source(source)
    gone = list(dict.fromkeys(replaces))
    with _lock():
        saved = _saved()
        for id in gone:
            _found(saved, id)
        same = _other_with_text(saved, kept, set(gone))
        if same and same.kind != checked_kind:
            raise _opposite(same, checked_kind)
        if same and not gone:
            return Added(same, [], [])
        remaining = [each for each in saved.tastes if each.id not in gone]
        made = same
        if made is None:
            if len(remaining) >= MAX_TASTES:
                raise UserError(
                    f"Taste keeps {MAX_TASTES} notes. Fix: remove old ones with "
                    "pmag taste remove"
                )
            number = _next_number(saved)
            made = Taste(
                id=f"t{number}",
                kind=checked_kind,
                text=kept,
                actor=actor(),
                at=datetime.now().astimezone(),
                topic=checked_topic,
                source=checked_source,
            )
            remaining.append(made)
            saved.next_number = number + 1
        _point_replaced(saved, gone, made.id)
        saved.removed |= dict.fromkeys(gone, datetime.now().astimezone())
        saved.tastes = remaining
        saved.save(_path())
    others = [
        each for each in saved.tastes if each.topic == made.topic and each is not made
    ]
    return Added(made, gone, others)


def edit_taste(
    id: str,
    *,
    text: str | None = None,
    kind: str | None = None,
    topic: str | None = None,
    source: str | None = None,
) -> Taste:
    if text is None and kind is None and topic is None and source is None:
        raise UserError(
            "Nothing to change. Fix: give new text, --kind, --topic or --source"
        )
    checked_kind = None if kind is None else _one_kind(kind)
    checked_topic = None if topic is None else _one_topic(topic)
    checked_source = _checked_source(source)
    with _lock():
        saved = _saved()
        note = _found(saved, id)
        new_text = (
            note.text
            if text is None
            else checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
        )
        changes_text = new_text.casefold() != note.text.casefold()
        if changes_text and (same := _other_with_text(saved, new_text, {id})):
            raise UserError(
                f"{same.id} already says that. Fix: pmag taste remove {id}, "
                f"or pmag taste add --replaces {id} --replaces {same.id}"
            )
        now = datetime.now().astimezone()
        if changes_text or (checked_kind and checked_kind != note.kind):
            note.said_at = now
        elif not note.said_at:
            note.said_at = _last_said(note)
        note.text = new_text
        note.kind = checked_kind or note.kind
        note.topic = checked_topic or note.topic
        note.source = note.source if checked_source is None else checked_source
        note.changed_at = now
        note.changed_by = actor()
        saved.save(_path())
    return note


def current_taste(id: str) -> str | None:
    saved = _saved()
    live = {each.id for each in saved.tastes}
    seen: set[str] = set()
    while id not in live:
        if id in seen or id not in saved.replaced:
            return None
        seen.add(id)
        id = saved.replaced[id]
    return id


def changed_since(when: datetime) -> list[str]:
    saved = _saved()
    return [
        *(each.id for each in saved.tastes if (each.changed_at or each.at) > when),
        *(id for id, at in saved.removed.items() if at > when),
    ]


def taste_row(each: Taste) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": each.id,
        "kind": each.kind,
        "topic": each.topic,
        "by": each.actor,
        "text": each.text,
        "source": each.source,
        "at": each.at.isoformat(),
    }
    if each.changed_at:
        row["changed_at"] = each.changed_at.isoformat()
        row["changed_by"] = each.changed_by
    return row


def _last_said(each: Taste) -> datetime:
    return each.said_at or each.changed_at or each.at


def _by_topic(notes: list[Taste]) -> list[Taste]:
    return sorted(notes, key=lambda each: TOPICS.index(each.topic))


def _matching_tastes(
    kinds: Sequence[str], topics: Sequence[str] | None = None
) -> list[Taste]:
    _checked_kinds(kinds)
    topics = topics or []
    _checked_topics(topics)
    return [
        each
        for each in _saved().tastes
        if (not kinds or each.kind in kinds) and (not topics or each.topic in topics)
    ]


def newest_tastes(
    kinds: Sequence[str], topics: Sequence[str] | None = None
) -> list[Taste]:
    return sorted(_matching_tastes(kinds, topics), key=_last_said, reverse=True)


def short_taste_row(each: Taste) -> dict[str, str]:
    return {
        "id": each.id,
        "kind": each.kind,
        "topic": each.topic,
        "by": each.actor,
        "day": _last_said(each).date().isoformat(),
        "text": each.text,
    }


def topic_rows(notes: list[Taste]) -> list[dict[str, Any]]:
    return [taste_row(each) for each in _by_topic(notes)]


def taste_rows(kinds: Sequence[str]) -> list[dict[str, Any]]:
    return topic_rows(_matching_tastes(kinds))


def remove_tastes(ids: list[str]) -> list[str]:
    with _lock():
        saved = _saved()
        for id in ids:
            _found(saved, id)
        saved.tastes = [each for each in saved.tastes if each.id not in ids]
        saved.removed |= dict.fromkeys(ids, datetime.now().astimezone())
        saved.replaced = {
            old: new for old, new in saved.replaced.items() if new not in ids
        }
        saved.save(_path())
    return list(dict.fromkeys(ids))


def about_style() -> str:
    return _saved().about


def set_about(text: str) -> str:
    kept = checked_text(text, ABOUT_LENGTH, "The description of a style", minimum=1)
    with _lock():
        saved = _saved()
        saved.about = kept
        saved.save(_path())
    return kept


def guesses() -> list[Guess]:
    return _saved().unsure


def _found_guess(saved: Tastes, id: str) -> Guess:
    for each in saved.unsure:
        if each.id == id:
            return each
    what = f"guess {id}" if re.fullmatch(r"u\d+", id) else "such guess"
    raise UserError(f"There is no {what}. Fix: pmag taste unsure list")


def _refuse_a_settled_guess(saved: Tastes, text: str) -> None:
    said = text.casefold()
    if said in saved.dropped:
        raise UserError("The user said no to that before. Fix: don't ask it again")
    if _other_with_text(saved, text, set()):
        raise UserError("That is a taste note already. Fix: pmag taste list")
    if any(each.text.casefold() == said for each in saved.unsure):
        raise UserError("That is asked already. Fix: pmag taste unsure list")


def add_guess(question: str, kind: str, topic: str, text: str) -> Guess:
    checked_question = checked_text(question, QUESTION_LENGTH, "A question", minimum=1)
    checked_kind, checked_topic = _one_kind(kind), _one_topic(topic)
    kept = checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    with _lock():
        saved = _saved()
        _refuse_a_settled_guess(saved, kept)
        if len(saved.unsure) >= MAX_GUESSES:
            raise UserError(
                f"{MAX_GUESSES} guesses wait for an answer. Fix: wait, or remove one "
                "with pmag taste unsure remove"
            )
        made = Guess(
            id=f"u{saved.next_guess}",
            question=checked_question,
            kind=checked_kind,
            topic=checked_topic,
            text=kept,
        )
        saved.next_guess += 1
        saved.unsure.append(made)
        saved.save(_path())
    return made


def remove_guess(id: str) -> None:
    with _lock():
        saved = _saved()
        saved.unsure.remove(_found_guess(saved, id))
        saved.save(_path())


def answer_guess(id: str, yes: bool) -> str | None:
    guess = _found_guess(_saved(), id)
    note = None
    if yes:
        note = add_taste(guess.kind, guess.text, guess.topic, "answered question").made
    with _lock():
        saved = _saved()
        saved.unsure = [each for each in saved.unsure if each.id != id]
        if not yes:
            saved.dropped.append(guess.text.casefold())
        saved.save(_path())
    return note.id if note else None
