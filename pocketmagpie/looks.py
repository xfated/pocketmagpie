import math
from pathlib import Path
from typing import NamedTuple

from pydantic import Field

from pocketmagpie.state import Folder, Seconds, State, folder_settings, locked

STILL_ROUNDING_SECONDS = 0.05


class Look(State):
    file: str
    first: Seconds
    last: Seconds
    spacing: Seconds


class Looks(State):
    looks: list[Look] = Field(default_factory=list)


def _looks_path(folder: Folder) -> Path:
    return folder.state / "looks.json"


def _saved_looks(folder: Folder) -> list[Look]:
    path = _looks_path(folder)
    return Looks.load(path).looks if path.exists() else []


def look_at(file_id: str, times: list[Seconds]) -> Look:
    spacing = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else 0
    return Look(file=file_id, first=times[0], last=times[-1], spacing=round(spacing, 6))


def record_looks(folder: Folder, made: list[Look]) -> None:
    with locked(folder.state / "stamps/looks.lock"):
        Looks(looks=[*_saved_looks(folder), *made]).save(_looks_path(folder))


def checked(folder: Folder, file_id: str, start: Seconds, end: Seconds) -> bool:
    gap = folder_settings(folder).checks.gap
    close = sorted(
        (look.first - gap / 2, look.last + gap / 2)
        for look in _saved_looks(folder)
        if look.file == file_id and look.spacing <= gap + STILL_ROUNDING_SECONDS
    )
    spans: list[list[Seconds]] = []
    for first, last in close:
        if spans and first <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], last)
        else:
            spans.append([first, last])
    return any(
        first - STILL_ROUNDING_SECONDS <= start and end <= last + STILL_ROUNDING_SECONDS
        for first, last in spans
    )


def stills_needed(start: Seconds, end: Seconds, gap: Seconds) -> int:
    return math.ceil((end - start) / gap - 1e-6) + 1


class CheckSpan(NamedTuple):
    id: str
    clip: str
    start: Seconds
    end: Seconds
