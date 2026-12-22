import math
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import AwareDatetime, Field

from pocketmagpie.state import Folder, Seconds, State, folder_settings, locked

STILL_ROUNDING_SECONDS = 0.05


class Look(State):
    file: str
    first: Seconds
    last: Seconds
    spacing: Seconds
    frame_seconds: Seconds = 0
    reaches_end: bool = False
    at: AwareDatetime | None = None


class Looks(State):
    looks: list[Look] = Field(default_factory=list)


def _looks_path(folder: Folder) -> Path:
    return folder.state / "looks.json"


def _saved_looks(folder: Folder) -> list[Look]:
    path = _looks_path(folder)
    return Looks.load(path).looks if path.exists() else []


def look_at(
    file_id: str, times: list[Seconds], frame_seconds: Seconds, reaches_end: bool
) -> Look:
    spacing = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else 0
    return Look(
        file=file_id,
        first=times[0],
        last=times[-1],
        spacing=spacing,
        frame_seconds=frame_seconds,
        reaches_end=reaches_end,
        at=datetime.now().astimezone(),
    )


def record_looks(folder: Folder, made: list[Look]) -> None:
    with locked(folder.state / "stamps/looks.lock"):
        Looks(looks=[*_saved_looks(folder), *made]).save(_looks_path(folder))


def _covered(look: Look, gap: Seconds) -> tuple[Seconds, Seconds] | None:
    if look.spacing > gap + look.frame_seconds + STILL_ROUNDING_SECONDS:
        return None
    reach = max(gap / 2, look.frame_seconds)
    return look.first - reach, math.inf if look.reaches_end else look.last + reach


def checker(
    folder: Folder, as_of: datetime | None = None
) -> Callable[[str, Seconds, Seconds], bool]:
    gap = folder_settings(folder).checks.gap
    looks = [
        look
        for look in _saved_looks(folder)
        if as_of is None or look.at is None or look.at <= as_of
    ]

    def is_checked(file_id: str, start: Seconds, end: Seconds) -> bool:
        close = sorted(
            covered
            for look in looks
            if look.file == file_id and (covered := _covered(look, gap))
        )
        spans: list[list[Seconds]] = []
        for first, last in close:
            if spans and first <= spans[-1][1]:
                spans[-1][1] = max(spans[-1][1], last)
            else:
                spans.append([first, last])
        return any(
            first - STILL_ROUNDING_SECONDS <= start
            and end <= last + STILL_ROUNDING_SECONDS
            for first, last in spans
        )

    return is_checked


def checked(folder: Folder, file_id: str, start: Seconds, end: Seconds) -> bool:
    return checker(folder)(file_id, start, end)
