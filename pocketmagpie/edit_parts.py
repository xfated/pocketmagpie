import json
from collections.abc import Iterator
from typing import Any

from pocketmagpie import edit
from pocketmagpie.edit import Plan
from pocketmagpie.edit_changes import EMPTIED_WHEN_REMOVED
from pocketmagpie.state import Folder, UserError

LISTS = (
    "clips",
    *(name for name, kind in EMPTIED_WHEN_REMOVED.items() if kind is list),
)
IN_THE_CLIP_LINE = {"clip", "in", "until", "why", "then"}
IN_THE_INSET_LINE = {"clip", "in", "from", "to", "box", "out"}
IN_THE_COLLAGE_LINE = {"from", "to", "cells"}
IN_THE_SOUND_LINE = {"sound", "at"}


def outline(folder: Folder) -> list[str]:
    given = edit.show(folder, as_seconds=True)
    lines = [f"{name} {given[name]:g}" for name in ("song_start", "song_delay")]
    began = 0.0
    for number, clip in enumerate(given["clips"], 1):
        lines.append(_clip_line(f"clips/{number}", clip, began))
        began = clip["until"]
    for name, line in (
        ("effects", _effect_line),
        ("insets", _inset_line),
        ("collages", _collage_line),
        ("sounds", _sound_line),
    ):
        lines += [
            line(f"{name}/{number}", each)
            for number, each in enumerate(given.get(name, []), 1)
        ]
    if mix := given.get("mix"):
        lines.append(_line("mix", list(mix), timed_settings(mix)))
    return lines


def parts(folder: Folder, asked: str) -> dict[str, Any]:
    given = edit.show(folder)
    found: dict[str, Any] = {}
    for part in asked.split(","):
        found |= _part(given, part.strip())
    return found


def _part(given: dict[str, Any], asked: str) -> dict[str, Any]:
    name, slash, numbers = asked.partition("/")
    if name not in Plan.model_fields:
        raise _unknown(given, name)
    if name not in LISTS:
        if slash:
            raise UserError(f"{asked}: {name} is one part. Fix: --show {name}")
        return {name: given.get(name, {})}
    items = given.get(name, [])
    first, last = _range(numbers) if slash else (1, len(items))
    if slash and not 1 <= first <= last <= len(items):
        raise UserError(
            f"{asked}: the edit has {len(items)} {name}, counted from 1. "
            "Fix: give numbers among them, which --outline shows"
        )
    return {f"{name}/{number}": items[number - 1] for number in range(first, last + 1)}


def _range(numbers: str) -> tuple[int, int]:
    first, dash, last = numbers.partition("-")
    last = last if dash else first
    if not (first.isdecimal() and last.isdecimal()):
        return 0, 0
    return int(first), int(last)


def _unknown(given: dict[str, Any], name: str) -> UserError:
    counts = ", ".join(f"{each} {len(given.get(each, []))}" for each in LISTS)
    single = ", ".join(each for each in Plan.model_fields if each not in LISTS)
    return UserError(
        f"The edit has no {name}. It has {counts}, and {single}. "
        "Fix: name those, such as --show clips/1-2,mix"
    )


def _clip_line(path: str, clip: dict[str, Any], began: float) -> str:
    facts = _set_fields(clip, IN_THE_CLIP_LINE)
    then = clip["then"]["transition"]
    if then != "cut":
        facts.append(f"then {then}")
    head = f"{path} {_span(began, clip['until'])} {clip['clip']} in {_at(clip['in'])}"
    return _line(head, facts, timed_settings(clip))


def _inset_line(path: str, inset: dict[str, Any]) -> str:
    span = _span(inset["from"], inset["to"])
    head = f"{path} {span} {inset['clip']} in {_at(inset['in'])}"
    return _line(head, _set_fields(inset, IN_THE_INSET_LINE), timed_settings(inset))


def _effect_line(path: str, effect: dict[str, Any]) -> str:
    settings = effect.get("settings", {})
    head = f"{path} {_span(effect.get('from', 0), effect['to'])} {effect['effect']}"
    if words := settings.get("words"):
        head += " " + json.dumps(words, ensure_ascii=False)
    said = [*timed_settings(settings), *(["by_hand"] if effect.get("by_hand") else [])]
    return f"{head} {', '.join(said)}".rstrip()


def _collage_line(path: str, collage: dict[str, Any]) -> str:
    cells = f"{len(collage['cells'])} cells"
    head = f"{path} {_span(collage['from'], collage['to'])} {cells}"
    return _line(
        head, _set_fields(collage, IN_THE_COLLAGE_LINE), timed_settings(collage)
    )


def _sound_line(path: str, sound: dict[str, Any]) -> str:
    head = f"{path} {_at(sound['at'])} {sound['sound']}"
    return _line(head, _set_fields(sound, IN_THE_SOUND_LINE), [])


def _line(head: str, facts: list[str], keyed: list[str]) -> str:
    if keyed:
        facts = [*facts, f"keys {', '.join(keyed)}"]
    return f"{head} {', '.join(facts)}".rstrip()


def _set_fields(part: dict[str, Any], already_said: set[str]) -> list[str]:
    return [name for name in part if name not in already_said]


def timed_settings(part: object) -> list[str]:
    return list(_timed_paths(part, ()))


def _timed_paths(value: object, path: tuple[str, ...]) -> Iterator[str]:
    if _is_timed(value):
        yield "/".join(path)
    elif isinstance(value, dict):
        for name, inner in value.items():
            if path and _is_a_time_in_the_reel((path[-1], name), inner):
                yield "/".join((*path, name))
            yield from _timed_paths(inner, (*path, name))
    elif isinstance(value, list):
        for number, inner in enumerate(value, 1):
            yield from _timed_paths(inner, (*path, str(number)))


def _is_a_time_in_the_reel(names: tuple[str, str], value: object) -> bool:
    named_so = names[1] in ("at", "until") or names == ("opens", "from")
    return named_so and isinstance(value, int | float)


def _is_timed(value: object) -> bool:
    return isinstance(value, list) and any(
        isinstance(item, dict)
        and (
            "lands" in item
            or {"place", "from"} <= item.keys()
            or isinstance(item.get("at"), int | float)
        )
        for item in value
    )


def _span(start: float, end: float) -> str:
    return f"{start:.2f}-{end:.2f}"


def _at(seconds: float) -> str:
    return f"{seconds:.2f}"
