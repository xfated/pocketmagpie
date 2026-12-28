from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field

from pocketmagpie import techniques
from pocketmagpie.chat import SHEETS, installed_kit
from pocketmagpie.notes import checked_text
from pocketmagpie.reference import reference_path
from pocketmagpie.sheets import part_sheet
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    locked,
    replace_file,
)

ABOUT_LENGTH = 400
LONGEST_PART_SECONDS = 8
SHARES_LENGTH = 160
LOST_LENGTH = 200
STILLS = 12
SUFFIXES = (".json", ".jpg")


class Step(State):
    effect: str | None = None
    on: str
    from_: Seconds = Field(alias="from")
    to: Seconds
    job: Literal["announce", "hit", "rest", "hand_over"]


class Part(State):
    name: str
    about: str
    steps: list[Step] = Field(default_factory=list, exclude_if=lambda steps: not steps)
    shares: str = Field(default="", exclude_if=lambda shares: not shares)
    lost_without: str = Field(default="", exclude_if=lambda lost: not lost)
    length: Seconds
    by: str
    at: AwareDatetime


def folder() -> Path:
    return Path.home() / ".pocketmagpie/reference-parts"


def _lock() -> Path:
    # pmag import locks each folder of ~/.pocketmagpie by this name.
    return folder().with_name("reference-parts.lock")


def _file(name: str, suffix: str) -> Path:
    return folder() / f"{name}{suffix}"


def sheet_path(name: str) -> Path:
    return _file(name, ".jpg")


def shared_sheet_name(name: str) -> str:
    return f"part-{name}.jpg"


def _names() -> list[str]:
    return sorted(path.stem for path in folder().glob("*.json"))


def _sheet_of(name: str) -> Path | None:
    path = sheet_path(name)
    # A link could lead to any file on this Mac.
    return path if path.is_file() and not path.is_symlink() else None


def every() -> list[tuple[Part, Path | None]]:
    techniques.refuse_linked(folder())
    return [(Part.load(_file(name, ".json")), _sheet_of(name)) for name in _names()]


def _check_stretch(
    start: Seconds, end: Seconds, duration: Seconds, half_a_frame: Seconds
) -> None:
    if not end > start:
        raise UserError("--end must be after --start. Fix: give a later --end")
    # A reading rounds its length, so an end taken from it can lie just past the video.
    if start < 0 or start >= duration or end > duration + half_a_frame:
        raise UserError(
            f"{start:g} to {end:g} s is not all in the video, which is "
            f"{duration:.2f} s long. Fix: change --start or --end"
        )
    if round(end - start, 3) > LONGEST_PART_SECONDS:
        raise UserError(
            f"A part is at most {LONGEST_PART_SECONDS} s. Fix: keep a shorter stretch"
        )


def checked_words(text: str, limit: int, noun: str, fix: str) -> str:
    try:
        return checked_text(text, limit, noun, 1)
    except UserError as error:
        if "Fix:" in str(error):
            raise
        raise UserError(f"{error} Fix: {fix}") from None


def _optional_words(text: str | None, limit: int, option: str) -> str:
    if text is None:
        return ""
    return checked_words(text, limit, option, f"change {option}")


def keep(
    folder_: Folder,
    reference: str,
    name: str,
    start: Seconds,
    end: Seconds,
    about: str,
    steps: Sequence[Step] = (),
    shares: str | None = None,
    lost_without: str | None = None,
) -> Part:
    techniques.check_name(name)
    about = checked_text(about, ABOUT_LENGTH, "About", 1)
    if steps and lost_without is None:
        raise UserError(
            "--steps needs --lost-without. Fix: say what the viewer loses without "
            "this part, or don't keep it"
        )
    shares = _optional_words(shares, SHARES_LENGTH, "--shares")
    lost_without = _optional_words(lost_without, LOST_LENGTH, "--lost-without")
    path, video = reference_path(folder_, reference)
    _check_stretch(start, end, video.duration, 0.5 / video.fps)
    last_frame = max(round(video.duration * video.fps) - 1, 0)
    first = min(round(start * video.fps), last_frame)
    last = min(max(first, round(end * video.fps) - 1), last_frame)
    sheet = part_sheet(path, video, first, last, STILLS)
    techniques.refuse_linked(folder())
    folder().mkdir(parents=True, exist_ok=True)
    with locked(_lock()):
        if _file(name, ".json").exists():
            raise UserError(
                f"The name {name} is already used. Fix: choose another name"
            )
        replace_file(sheet_path(name), sheet)
        made = Part(
            name=name,
            about=about,
            steps=list(steps),
            shares=shares,
            lost_without=lost_without,
            length=round(end - start, 3),
            by=actor(),
            at=datetime.now().astimezone(),
        )
        made.save(_file(name, ".json"))
    return made


def _sheets_shared_with_editor(name: str) -> list[Path]:
    return list((installed_kit() / SHEETS).glob(f"*-{shared_sheet_name(name)}"))


def forget(name: str) -> list[str]:
    techniques.check_name(name)
    techniques.refuse_linked(folder())
    if not _file(name, ".json").is_file():
        raise UserError(
            f"There is no part called {name}. Fix: choose from "
            f"{', '.join(_names()) or 'none yet'} (pmag reference parts)"
        )
    with locked(_lock()):
        removed = []
        for suffix in SUFFIXES:
            path = _file(name, suffix)
            if path.is_symlink() or path.is_file():
                path.unlink()
                removed.append(path.name)
        for path in _sheets_shared_with_editor(name):
            path.unlink()
    return removed
