import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.download import download_pinned
from pocketmagpie.state import (
    UserError,
    refuse_devices,
    refuse_own_link,
)

CATALOGUE = Path(__file__).with_name("fonts.json")
FETCH_COMMAND = "pmag fetch-fonts"
# The fonts above this are mostly Chinese, Japanese and Korean ones of up to 15 MB:
# without them the whole set is about 20 MB instead of 200.
LARGE_BYTES = 1_400_000
LARGE_LANGUAGES = ("Simplified Chinese", "Traditional Chinese", "Japanese", "Korean")
DOWNLOADS_AT_ONCE = 8


class Style(NamedTuple):
    url: str
    sha256: str
    bytes: int
    thick: bool


class Family(NamedTuple):
    kind: str
    moods: list[str]
    use: str
    licence: str
    languages: list[str]
    pairs: list[str]
    nearest_to: list[str]
    styles: dict[str, Style]


class Fetched(NamedTuple):
    fetched: list[str]
    left_out: list[str]


@cache
def catalogue() -> dict[str, Family]:
    found = {}
    for name, facts in json.loads(CATALOGUE.read_text()).items():
        styles = {each: Style(**made) for each, made in facts.pop("styles").items()}
        found[name] = Family(**facts, styles=styles)
    return found


def full_name(family: str, style: str) -> str:
    return family if style == "Regular" else f"{family} {style}"


def styles(families: dict[str, Family] | None = None) -> dict[str, Style]:
    return {
        full_name(family, name): style
        for family, facts in (catalogue() if families is None else families).items()
        for name, style in facts.styles.items()
    }


def name_in_set(name: str) -> str | None:
    every = styles()
    if name in every:
        return name
    return next((each for each in every if each.lower() == name.lower()), None)


def folder() -> Path:
    return Path.home() / ".pocketmagpie/fonts"


def path_of(style: Style) -> Path:
    return folder() / f"{style.sha256[:24]}.ttf"


def _is_there(style: Style) -> bool:
    path = path_of(style)
    refuse_own_link(path)
    return path.is_file()


def file_of(name: str) -> Path | None:
    found = name_in_set(name)
    if found is None:
        return None
    style = styles()[found]
    if not _is_there(style):
        large = f' "{found}"' if style.bytes > LARGE_BYTES else ""
        raise UserError(
            f"{name!r} is in the font set but not downloaded. "
            f"Fix: {FETCH_COMMAND}{large}"
        )
    return path_of(style)


def not_fetched(family: str) -> list[str]:
    every = styles({family: catalogue()[family]})
    return [name for name, style in every.items() if not _is_there(style)]


def downloaded() -> dict[str, Path]:
    return {
        name: path_of(style) for name, style in styles().items() if _is_there(style)
    }


def not_fetched_by_default() -> list[str]:
    return [
        name
        for name, style in styles().items()
        if style.bytes <= LARGE_BYTES and not _is_there(style)
    ]


def _names(family: str, facts: Family) -> list[str]:
    return [family, *styles({family: facts})]


def matching(find: str) -> dict[str, Family]:
    wanted = find.lower()
    return {
        family: facts
        for family, facts in catalogue().items()
        if any(
            wanted in each.lower()
            for each in (
                *_names(family, facts),
                facts.kind,
                *facts.moods,
                *facts.languages,
                *facts.nearest_to,
            )
        )
    }


def _asked_for_by_name_or_language(find: str, family: str, facts: Family) -> bool:
    wanted = find.lower()
    named = wanted in (each.lower() for each in _names(family, facts))
    by_language = any(
        f" {each.lower()}".endswith(f" {wanted}")
        for each in facts.languages
        if each in LARGE_LANGUAGES
    )
    return named or (bool(wanted) and by_language)


def _fetch_one(style: Style) -> None:
    target = path_of(style)
    refuse_devices(target)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fetch-") as made:
        part = Path(made) / target.name
        download_pinned(style.url, part, style.sha256, style.bytes, FETCH_COMMAND)
        part.replace(target)


def _fetch_all(wanted: dict[str, Style]) -> dict[str, Exception]:
    failed: dict[str, Exception] = {}
    folder().mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(DOWNLOADS_AT_ONCE) as pool:
        running = {
            name: pool.submit(_fetch_one, style) for name, style in wanted.items()
        }
    for name, each in running.items():
        try:
            each.result()
        except (OSError, HTTPException, UserError) as error:
            failed[name] = error
    return failed


def fetch(find: str = "") -> Fetched:
    chosen = matching(find)
    if not chosen:
        raise UserError(f"No font in the set matches {find!r}. Fix: pmag fonts")
    missing = {
        name: style for name, style in styles(chosen).items() if not _is_there(style)
    }
    asked_for = styles(
        {
            family: facts
            for family, facts in chosen.items()
            if _asked_for_by_name_or_language(find, family, facts)
        }
    )
    left_out = [
        name
        for name, style in missing.items()
        if style.bytes > LARGE_BYTES and name not in asked_for
    ]
    wanted = {name: missing[name] for name in missing if name not in left_out}
    failed = _fetch_all(wanted)
    if failed:
        again = f'{FETCH_COMMAND} "{find}"' if find else FETCH_COMMAND
        raise UserError(
            f"{len(failed)} of {len(wanted)} fonts could not be downloaded: "
            f"{', '.join(failed)} ({next(iter(failed.values()))}). The others are "
            "kept. Fix: check the internet connection and disk space, then run: "
            f"{again}"
        )
    return Fetched(list(wanted), left_out)
