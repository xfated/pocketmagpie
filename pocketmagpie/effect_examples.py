import http.client
import ssl
import time
import urllib.error
from collections.abc import Sequence
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import Field, TypeAdapter

from pocketmagpie import effect_recipes
from pocketmagpie.download import keep_pinned
from pocketmagpie.effect_choices import name_key
from pocketmagpie.state import State, UserError, config_path, refuse_own_link

# Footage of the owner of pocketmagpie.com: fetched, never put in this public repo.
ADDRESS = "https://pocketmagpie.com/effects/"
# The same number as NEW_EFFECT_DAYS of the website.
NEW_FOR_DAYS = 30
TIMEOUT_SECONDS = 10
PAUSE_AFTER_FAILURE_SECONDS = 30
FETCH_COMMAND = "pmag effect-examples fetch"
LIST = Path(__file__).with_name("effect_examples.json")
CANT_REACH = (
    "The example videos need the internet the first time, and pocketmagpie.com "
    "can't be reached. Fix: connect to the internet and try again"
)

_paused_until = 0.0
_retries = 0


class Unreachable(UserError):
    pass


class Pinned(NamedTuple):
    size: int
    sha256: str


class Way(State):
    name: str
    added: date | None = None
    video: Pinned
    still: Pinned


class Example(State):
    video: Pinned
    still: Pinned
    added: date | None = None
    ways: list[Way] = Field(default_factory=list)


class Files(NamedTuple):
    video: str
    still: str


@cache
def examples() -> dict[str, Example]:
    return TypeAdapter(dict[str, Example]).validate_json(LIST.read_bytes())


def files(effect: str, way: str | None = None) -> Files:
    slug = effect_recipes.slug(f"{effect} {way}" if way else effect)
    return Files(f"{slug}.mp4", f"{slug}.jpg")


@cache
def pins() -> dict[str, Pinned]:
    found: dict[str, Pinned] = {}
    for effect, example in examples().items():
        shown: list[tuple[Files, Example | Way]] = [(files(effect), example)]
        shown += [(files(effect, way.name), way) for way in example.ways]
        for names, each in shown:
            found |= {names.video: each.video, names.still: each.still}
    return found


def folder() -> Path:
    return config_path().with_name("effect-examples")


def _local(file: str) -> str | None:
    path = folder() / file
    is_whole = path.is_file() and path.stat().st_size == pins()[file].size
    return str(path) if is_whole else None


def _with_local(name: str, found: Files) -> dict[str, Any]:
    return {"name": name, "video": _local(found.video), "still": _local(found.still)}


def listing() -> list[dict[str, Any]]:
    return [
        _with_local(effect, files(effect))
        | {
            "ways": [
                _with_local(way.name, files(effect, way.name)) for way in example.ways
            ]
        }
        for effect, example in examples().items()
    ]


def listed_names() -> dict[str, str]:
    return {name_key(effect): effect for effect in examples()}


def _files_of(names: Sequence[str]) -> list[str]:
    if not names:
        return list(pins())
    by_key = listed_names()
    if unknown := [name for name in names if name_key(name) not in by_key]:
        raise UserError(
            f"No example of {', '.join(unknown)}. Fix: pmag effect-examples list"
        )
    wanted: list[str] = []
    for effect in dict.fromkeys(by_key[name_key(name)] for name in names):
        wanted += files(effect)
        for way in examples()[effect].ways:
            wanted += files(effect, way.name)
    return wanted


def fetch(names: Sequence[str] = ()) -> int:
    wanted, failures = _files_of(names), []
    for file in wanted:
        try:
            kept(file)
        except UserError as error:
            failures.append(str(error))
    if failures:
        raise UserError(
            f"{len(failures)} of {len(wanted)} files weren't fetched. {failures[0]}"
        )
    return len(wanted)


def is_new(added: date | None, today: date) -> bool:
    return added is not None and (today - added).days < NEW_FOR_DAYS


def try_again_now() -> None:
    global _paused_until, _retries
    _paused_until = 0.0
    _retries += 1


def kept(file: str) -> Path:
    global _paused_until
    if file not in pins():
        raise UserError(
            f"There is no example file {file}. Fix: pmag effect-examples list"
        )
    pinned, target = pins()[file], folder() / file
    refuse_own_link(target)
    if time.monotonic() < _paused_until and not target.is_file():
        raise Unreachable(CANT_REACH)
    retries_before = _retries
    try:
        keep_pinned(
            ADDRESS + file,
            target,
            pinned.sha256,
            FETCH_COMMAND,
            pinned.size,
            timeout=TIMEOUT_SECONDS,
        )
    except urllib.error.HTTPError as error:
        raise UserError(
            f"pocketmagpie.com didn't give {file} ({error.code}). Fix: update pmag"
        ) from None
    except (
        urllib.error.URLError,
        TimeoutError,
        ConnectionError,
        ssl.SSLError,
        http.client.HTTPException,
    ):
        if retries_before == _retries:
            _paused_until = time.monotonic() + PAUSE_AFTER_FAILURE_SECONDS
        raise Unreachable(CANT_REACH) from None
    except OSError as error:
        raise UserError(
            f"{file} couldn't be saved: {error.strerror}. Fix: make room on the disk "
            "and try again"
        ) from None
    return target
