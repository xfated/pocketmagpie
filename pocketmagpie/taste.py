import re
from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import AwareDatetime, Field

from pocketmagpie.notes import checked_text
from pocketmagpie.state import State, UserError, actor, config_path, locked

TASTE_LENGTH = 300
MAX_TASTES = 100

Kind = Literal["like", "dislike", "habit"]
KINDS: tuple[Kind, ...] = get_args(Kind)


class Taste(State):
    id: str
    kind: Kind
    text: str
    actor: str
    at: AwareDatetime


class Tastes(State):
    next_number: int = 1
    tastes: list[Taste] = Field(default_factory=list)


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


def _next_number(saved: Tastes) -> int:
    numbers = [int(each.id[1:]) for each in saved.tastes]
    return max([saved.next_number - 1, *numbers]) + 1


def add_taste(kind: str, text: str) -> Taste:
    [checked_kind] = _checked_kinds([kind])
    kept = checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    with _lock():
        saved = _saved()
        same = [
            each
            for each in saved.tastes
            if each.kind == checked_kind and each.text.casefold() == kept.casefold()
        ]
        if same:
            return same[0]
        if len(saved.tastes) >= MAX_TASTES:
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
        )
        saved.tastes.append(made)
        saved.next_number = number + 1
        saved.save(_path())
    return made


def taste_rows(kinds: list[str]) -> list[dict[str, Any]]:
    _checked_kinds(kinds)
    wanted = set(kinds)
    return [
        {"id": each.id, "kind": each.kind, "by": each.actor, "text": each.text}
        for each in _saved().tastes
        if not wanted or each.kind in wanted
    ]


def remove_tastes(ids: list[str]) -> list[str]:
    with _lock():
        saved = _saved()
        known = {each.id for each in saved.tastes}
        for id in ids:
            if id not in known:
                what = f"taste note {id}" if re.fullmatch(r"t\d+", id) else "such note"
                raise UserError(f"There is no {what}. Fix: pmag taste list")
        saved.tastes = [each for each in saved.tastes if each.id not in ids]
        saved.save(_path())
    return list(dict.fromkeys(ids))
