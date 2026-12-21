import re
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


class Taste(State):
    id: str
    kind: Kind
    text: str
    actor: str
    at: AwareDatetime
    topic: Topic = "other"
    source: str | None = None
    changed_at: AwareDatetime | None = None
    changed_by: str | None = None


class Tastes(State):
    next_number: int = 1
    tastes: list[Taste] = Field(default_factory=list)
    replaced: dict[str, str] = Field(default_factory=dict)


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


def _checked_kinds(kinds: list[str]) -> list[Kind]:
    checked: list[Kind] = []
    for kind in kinds:
        for known in KINDS:
            if kind == known:
                checked.append(known)
                break
        else:
            raise UserError(
                f"Taste is one of {', '.join(KINDS)}. Fix: pick one with --kind"
            )
    return checked


def _checked_topics(topics: list[str]) -> list[Topic]:
    checked: list[Topic] = []
    for topic in topics:
        for known in TOPICS:
            if topic == known:
                checked.append(known)
                break
        else:
            raise UserError(
                f"Taste topic is one of {', '.join(TOPICS)}. Fix: pick one with --topic"
            )
    return checked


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


def _with_text(saved: Tastes, text: str, leaving: set[str]) -> list[Taste]:
    return [
        each
        for each in saved.tastes
        if each.id not in leaving and each.text.casefold() == text.casefold()
    ]


def _opposite(same: Taste) -> UserError:
    other = "dislike" if same.kind == "like" else "like"
    return UserError(
        f"{same.id} already says the opposite ({same.kind}). Fix: pmag taste edit "
        f"{same.id} --kind {other}, or add with --replaces {same.id}"
    )


def add_taste(
    kind: str,
    text: str,
    topic: str,
    source: str | None = None,
    replaces: tuple[str, ...] | list[str] = (),
) -> Added:
    [checked_kind] = _checked_kinds([kind])
    [checked_topic] = _checked_topics([topic])
    kept = checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    checked_source = _checked_source(source)
    leaving = set(replaces)
    with _lock():
        saved = _saved()
        for id in leaving:
            _found(saved, id)
        for same in _with_text(saved, kept, leaving):
            if same.kind != checked_kind:
                raise _opposite(same)
            return Added(same, [], [])
        remaining = [each for each in saved.tastes if each.id not in leaving]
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
        gone = list(dict.fromkeys(replaces))
        saved.replaced = {
            old: made.id if new in leaving else new
            for old, new in saved.replaced.items()
        } | {id: made.id for id in gone}
        saved.tastes = [*remaining, made]
        saved.next_number = number + 1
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
    checked_kind = None if kind is None else _checked_kinds([kind])[0]
    checked_topic = None if topic is None else _checked_topics([topic])[0]
    kept = (
        None
        if text is None
        else checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    )
    checked_source = _checked_source(source)
    with _lock():
        saved = _saved()
        note = _found(saved, id)
        new_text = kept or note.text
        for same in _with_text(saved, new_text, {id}):
            raise UserError(
                f"{same.id} already says that. Fix: pmag taste remove {id}, "
                f"or pmag taste add --replaces {id} --replaces {same.id}"
            )
        note.text = new_text
        note.kind = checked_kind or note.kind
        note.topic = checked_topic or note.topic
        note.source = note.source if checked_source is None else checked_source
        note.changed_at = datetime.now().astimezone()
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


def _row(each: Taste) -> dict[str, Any]:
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


def taste_rows(
    kinds: list[str], topics: list[str] | None = None
) -> list[dict[str, Any]]:
    _checked_kinds(kinds)
    topics = topics or []
    _checked_topics(topics)
    notes = [
        each
        for each in _saved().tastes
        if (not kinds or each.kind in kinds) and (not topics or each.topic in topics)
    ]
    notes.sort(key=lambda each: TOPICS.index(each.topic))
    return [_row(each) for each in notes]


def remove_tastes(ids: list[str]) -> list[str]:
    with _lock():
        saved = _saved()
        for id in ids:
            _found(saved, id)
        saved.tastes = [each for each in saved.tastes if each.id not in ids]
        saved.replaced = {
            old: new for old, new in saved.replaced.items() if new not in ids
        }
        saved.save(_path())
    return list(dict.fromkeys(ids))
