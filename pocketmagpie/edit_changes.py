import copy
import json
from collections import defaultdict
from typing import Any, NamedTuple

from pydantic import ValidationError

from pocketmagpie.edit import Plan, wrong_fields
from pocketmagpie.state import State, UserError

EMPTIED_WHEN_REMOVED: dict[str, type] = {
    "effects": list,
    "insets": list,
    "collages": list,
    "sounds": list,
    "mix": dict,
}
ALWAYS_KEPT = ("song_start", "song_delay", "clips")


class SetValue(State):
    set: str
    to: Any


class Remove(State):
    remove: str


class Insert(State):
    insert: str
    to: Any


Change = SetValue | Remove | Insert
KINDS: dict[str, type[Change]] = {"set": SetValue, "remove": Remove, "insert": Insert}
Segment = str | int


class Asked(NamedTuple):
    number: int
    change: Change
    path: str

    @property
    def parts(self) -> list[Segment]:
        return [
            int(part) if part.isdecimal() else part for part in self.path.split("/")
        ]

    @property
    def touched(self) -> list[Segment]:
        parts = self.parts
        inserts_at_a_number = isinstance(self.change, Insert) and isinstance(
            parts[-1], int
        )
        return parts[:-1] if inserts_at_a_number else parts

    def refusal(self, problem: str, fix: str) -> UserError:
        return UserError(f"Change {self.number} ({self.path}): {problem}. Fix: {fix}")


class ListEdits:
    def __init__(self, items: list[Any]) -> None:
        self.items = items
        self.removed: set[int] = set()
        self.before: defaultdict[int, list[Any]] = defaultdict(list)
        self.appended: list[Any] = []

    def apply(self) -> None:
        made: list[Any] = []
        for place, item in enumerate(self.items):
            made += self.before[place]
            if place not in self.removed:
                made.append(item)
        self.items[:] = made + self.appended


class Changing:
    def __init__(self, edit: dict[str, Any]) -> None:
        self.edit = copy.deepcopy(edit)
        self.lists: dict[int, ListEdits] = {}
        self.removed_keys: list[tuple[dict[str, Any], str]] = []

    def make(self, asked: Asked) -> None:
        match asked.change:
            case SetValue(to=value):
                holder, key = self._place(asked, asked.parts)
                holder[key] = value
            case Remove():
                self._remove(asked)
            case Insert(to=value):
                self._insert(asked, value)

    def made(self) -> dict[str, Any]:
        for each in self.lists.values():
            each.apply()
        for holder, key in self.removed_keys:
            del holder[key]
        return self.edit

    def _edits_of(self, items: list[Any]) -> ListEdits:
        return self.lists.setdefault(id(items), ListEdits(items))

    def _place(self, asked: Asked, parts: list[Segment]) -> tuple[Any, Any]:
        holder: Any = self.edit
        for depth, part in enumerate(parts[:-1]):
            key = _key_in(holder, part, asked, parts[:depth])
            if isinstance(holder, dict):
                holder.setdefault(key, {})
            holder = holder[key]
        last = _key_in(holder, parts[-1], asked, parts[:-1])
        return holder, last

    def _remove(self, asked: Asked) -> None:
        top, *below = asked.parts
        if not below and top in ALWAYS_KEPT:
            raise asked.refusal(f"{top} can't be removed", f"set {top} instead")
        _require_there(self.edit, asked)
        holder, key = self._place(asked, asked.parts)
        if isinstance(holder, list):
            self._edits_of(holder).removed.add(key)
        elif not below and top in EMPTIED_WHEN_REMOVED:
            holder[key] = EMPTIED_WHEN_REMOVED[top]()
        else:
            self.removed_keys.append((holder, key))

    def _insert(self, asked: Asked, value: Any) -> None:
        parts = asked.parts
        at_a_number = isinstance(parts[-1], int)
        target = asked.touched
        holder, key = self._place(asked, target)
        if isinstance(holder, dict):
            holder.setdefault(key, [])
        items = holder[key]
        if not isinstance(items, list):
            raise asked.refusal(
                f"{_joined(target)} isn't a list", "use set, or insert into a list"
            )
        edits = self._edits_of(items)
        if at_a_number:
            edits.before[_index_in(items, parts[-1], asked, target)].append(value)
        else:
            edits.appended.append(value)


def changed(edit: dict[str, Any], text: str) -> dict[str, Any]:
    asked = _asked(text)
    _refuse_unknown_keys(asked)
    _refuse_overlapping(asked)
    changing = Changing(edit)
    for each in asked:
        changing.make(each)
    return changing.made()


def _asked(text: str) -> list[Asked]:
    try:
        given = json.loads(text)
    except ValueError:
        given = None
    if not isinstance(given, list):
        raise UserError(
            "That isn't a JSON list of changes. Fix: give a list such as "
            '[{"set": "clips/3/in", "to": 2.1}]'
        )
    if not given:
        raise UserError("There are no changes in the list. Fix: give at least one")
    return [_one(number, each) for number, each in enumerate(given, 1)]


def _one(number: int, given: object) -> Asked:
    kinds = [name for name in KINDS if isinstance(given, dict) and name in given]
    if not isinstance(given, dict) or len(kinds) != 1:
        raise UserError(
            f'Change {number}: it is not one of "set", "remove" or "insert". Fix: give '
            'an object such as {"set": "clips/3/in", "to": 2.1}, {"remove": '
            '"effects/2"} or {"insert": "effects", "to": {...}}'
        )
    path = given[kinds[0]]
    try:
        change = KINDS[kinds[0]].model_validate(given)
    except ValidationError as error:
        place = f"Change {number} ({path})"
        raise UserError(
            "; ".join(wrong_fields(error, [place])) + ". Fix: change that change"
        ) from None
    return Asked(number, change, path)


def _refuse_unknown_keys(asked: list[Asked]) -> None:
    for each in asked:
        if each.parts[0] not in Plan.model_fields:
            keys = ", ".join(Plan.model_fields)
            raise each.refusal(
                f"the edit has no {each.parts[0]}", f"the edit has {keys}"
            )


def _refuse_overlapping(asked: list[Asked]) -> None:
    for place, later in enumerate(asked):
        for earlier in asked[:place]:
            if _overlap(earlier, later):
                raise later.refusal(
                    f"change {earlier.number} already changes {earlier.path}, "
                    "which holds this or lies inside it",
                    "make them one change",
                )


def _overlap(one: Asked, other: Asked) -> bool:
    for first, second in ((one, other), (other, one)):
        if isinstance(first.change, Insert):
            continue
        outer = first.parts
        inner = second.touched
        if inner[: len(outer)] == outer:
            return True
    return False


def _require_there(edit: dict[str, Any], asked: Asked) -> None:
    holder: Any = edit
    parts = asked.parts
    for depth, part in enumerate(parts):
        if isinstance(holder, dict) and isinstance(part, str) and part not in holder:
            raise asked.refusal(
                f"there is no {_joined(parts[: depth + 1])} to remove",
                "remove only what pmag build prints",
            )
        holder = holder[_key_in(holder, part, asked, parts[:depth])]


def _key_in(holder: Any, part: Segment, asked: Asked, above: list[Segment]) -> Any:
    if isinstance(holder, list):
        return _index_in(holder, part, asked, above)
    if not isinstance(holder, dict):
        raise asked.refusal(
            f"{_joined(above)} is a single value, with nothing inside it",
            f"set {_joined(above)} itself",
        )
    if isinstance(part, int):
        raise asked.refusal(
            f"{_joined(above)} is an object, so it needs a name and not a number",
            "give the name of the field",
        )
    return part


def _index_in(
    items: list[Any], part: Segment, asked: Asked, above: list[Segment]
) -> int:
    if not isinstance(part, int):
        raise asked.refusal(
            f"{_joined(above)} is a list, so it needs a number and not {part!r}",
            "count its items from 1",
        )
    if not 1 <= part <= len(items):
        raise asked.refusal(
            f"{_joined(above)} has {len(items)} items, counted from 1",
            "give one of those numbers, or insert into the list to add at its end",
        )
    return part - 1


def _joined(parts: list[Segment]) -> str:
    return "/".join(map(str, parts))
