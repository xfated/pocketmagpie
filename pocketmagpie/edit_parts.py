import json
from collections.abc import Iterator
from typing import Any

from pocketmagpie import edit
from pocketmagpie.edit import Plan
from pocketmagpie.state import Folder, UserError

LISTS = ("clips", "effects", "insets", "collages", "sounds")
UNSET: dict[str, Any] = {"song_start": 0, "song_delay": 0, "mix": {}}
IN_THE_CLIP_LINE = {"clip", "in", "until", "why", "then"}
IN_THE_INSET_LINE = {"clip", "in", "from", "to", "box", "out"}
IN_THE_COLLAGE_LINE = {"from", "to", "cells"}
IN_THE_SOUND_LINE = {"sound", "at"}


def outline(folder: Folder) -> list[str]:
    given = edit.show(folder, as_seconds=True)
    lines = [
        f"{name} {given[name]:g}"
        for name in ("song_start", "song_delay")
        if name in given
    ]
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
        lines.append(_line("mix", list(mix), _keyed(mix)))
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
        return {name: given.get(name, UNSET[name])}
    items = given.get(name, [])
    first, last = _range(numbers) if slash else (1, len(items))
    if slash and not 1 <= first <= last <= len(items):
        raise UserError(
            f"{asked}: the edit has {len(items)} {name}, counted from 1. "
            f"Fix: give numbers among them, such as --show {name}/1, or see them "
            "with --outline"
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
    then = clip.get("then", {}).get("transition", "cut")
    if then != "cut":
        facts.append(f"then {then}")
    head = f"{path} {_span(began, clip['until'])} {clip['clip']} in {_at(clip['in'])}"
    return _line(head, facts, _keyed(clip))


def _inset_line(path: str, inset: dict[str, Any]) -> str:
    span = _span(inset["from"], inset["to"])
    head = f"{path} {span} {inset['clip']} in {_at(inset['in'])}"
    return _line(head, _set_fields(inset, IN_THE_INSET_LINE), _keyed(inset))


def _effect_line(path: str, effect: dict[str, Any]) -> str:
    settings = effect.get("settings", {})
    head = f"{path} {_span(effect.get('from', 0), effect['to'])} {effect['effect']}"
    if words := settings.get("words"):
        head += " " + json.dumps(words, ensure_ascii=False)
    keyed = ", ".join(_keyed(settings))
    return f"{head} {keyed}".rstrip()


def _collage_line(path: str, collage: dict[str, Any]) -> str:
    cells = f"{len(collage['cells'])} cells"
    head = f"{path} {_span(collage['from'], collage['to'])} {cells}"
    return _line(head, _set_fields(collage, IN_THE_COLLAGE_LINE), _keyed(collage))


def _sound_line(path: str, sound: dict[str, Any]) -> str:
    head = f"{path} {_at(sound['at'])} {sound['sound']}"
    return _line(head, _set_fields(sound, IN_THE_SOUND_LINE), _keyed(sound))


def _line(head: str, facts: list[str], keyed: list[str]) -> str:
    if keyed:
        facts = [*facts, f"keys {', '.join(keyed)}"]
    return f"{head} {', '.join(facts)}".rstrip()


def _set_fields(part: dict[str, Any], already_said: set[str]) -> list[str]:
    return [name for name in part if name not in already_said]


def _keyed(part: object) -> list[str]:
    return list(_keyed_paths(part, ()))


def _keyed_paths(value: object, path: tuple[str, ...]) -> Iterator[str]:
    if _is_keys(value):
        yield "/".join(path)
    elif isinstance(value, dict):
        for name, inner in value.items():
            yield from _keyed_paths(inner, (*path, name))
    elif isinstance(value, list):
        for number, inner in enumerate(value, 1):
            yield from _keyed_paths(inner, (*path, str(number)))


def _is_keys(value: object) -> bool:
    return (
        isinstance(value, list)
        and bool(value)
        and all(
            isinstance(key, dict) and {"at", "value"} <= key.keys() for key in value
        )
    )


def _span(start: float, end: float) -> str:
    return f"{start:.2f}-{end:.2f}"


def _at(seconds: float | str) -> str:
    return seconds if isinstance(seconds, str) else f"{seconds:.2f}"
