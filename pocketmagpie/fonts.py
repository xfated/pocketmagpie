import json
import tempfile
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from http.client import HTTPException
from pathlib import Path
from typing import NamedTuple

from pocketmagpie.download import download
from pocketmagpie.state import (
    UserError,
    file_sha256,
    refuse_devices,
    refuse_own_link,
)

CATALOGUE = Path(__file__).with_name("fonts.json")
FETCH_COMMAND = "pmag fetch-fonts"
# The fonts above this are mostly Chinese, Japanese and Korean ones of up to 15 MB:
# without them the whole set is about 20 MB instead of 200.
LARGE_BYTES = 1_400_000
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


def set_name(name: str) -> str | None:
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


def kept(name: str) -> Path | None:
    found = set_name(name)
    if found is None:
        return None
    style = styles()[found]
    return path_of(style) if _is_there(style) else None


def not_downloaded(name: str) -> str:
    found = set_name(name)
    assert found
    family = next(
        family
        for family, facts in catalogue().items()
        if found in styles({family: facts})
    )
    large = f' "{family}"' if styles()[found].bytes > LARGE_BYTES else ""
    return (
        f"{name!r} is in the font set but not downloaded. Fix: {FETCH_COMMAND}{large}"
    )


def matching(find: str) -> dict[str, Family]:
    wanted = find.lower()
    return {
        name: facts
        for name, facts in catalogue().items()
        if any(
            wanted in each.lower()
            for each in (
                name,
                facts.kind,
                *facts.moods,
                *facts.languages,
                *facts.nearest_to,
            )
        )
    }


def _named_or_in_language(find: str) -> dict[str, Family]:
    wanted = find.lower()
    return {
        name: facts
        for name, facts in catalogue().items()
        if any(wanted in each.lower() for each in (name, *facts.languages))
    }


def _fetch_one(style: Style) -> None:
    target = path_of(style)
    refuse_devices(target)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fetch-") as made:
        part = Path(made) / target.name
        download(style.url, part, longest=style.bytes)
        if part.stat().st_size != style.bytes or file_sha256(part) != style.sha256:
            raise UserError(
                f"{style.url} is not the pinned file, so it was not kept. Fix: run "
                f"{FETCH_COMMAND} again, and if it keeps happening, ask the builder "
                "to check the pin"
            )
        part.replace(target)


def fetch(find: str = "") -> Fetched:
    chosen = matching(find)
    if not chosen:
        raise UserError(f"No font in the set matches {find!r}. Fix: pmag fonts")
    missing = {
        name: style for name, style in styles(chosen).items() if not _is_there(style)
    }
    asked_for = styles(_named_or_in_language(find)) if find else {}
    left_out = [
        name
        for name, style in missing.items()
        if style.bytes > LARGE_BYTES and name not in asked_for
    ]
    wanted = {
        name: style for name, style in missing.items() if name not in set(left_out)
    }
    try:
        folder().mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(DOWNLOADS_AT_ONCE) as pool:
            list(pool.map(_fetch_one, wanted.values()))
    except (OSError, HTTPException) as error:
        raise UserError(
            f"The fonts could not be downloaded ({error}). The finished ones are "
            "kept. Fix: check the internet connection and disk space, then run: "
            f"{FETCH_COMMAND}"
        ) from None
    return Fetched(list(wanted), left_out)
