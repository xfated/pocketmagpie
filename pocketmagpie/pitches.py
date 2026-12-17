from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, Field, ValidationError

from pocketmagpie import effects, transitions
from pocketmagpie.chat import share_sheet
from pocketmagpie.notes import checked_text
from pocketmagpie.presets import check_formats, presets
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips
from pocketmagpie.sheets import MAX_STILLS, storyboard_sheet
from pocketmagpie.state import Folder, Seconds, State, UserError, actor, locked

MAX_SHOTS = MAX_STILLS
LONGEST_TEXT = 600


class StoryShot(State):
    clip: str = Field(
        pattern=r"^c\d+$", description="A clip of the folder, such as c012."
    )
    start: Seconds = Field(ge=0)
    end: Seconds = Field(gt=0)
    still: Seconds | None = Field(
        None, description="The moment to show. Left out: the middle."
    )
    see: str = Field(min_length=1, max_length=200)
    why: str = Field(min_length=1, max_length=200)
    text: str | None = Field(
        None, max_length=200, description="Words on screen, if any."
    )
    tools: list[str] = Field(
        [], description="Names from pmag effects and pmag transitions."
    )


class Need(State):
    what: str = Field(min_length=1, max_length=300)
    shots: list[int] = Field(
        [], description="The shots, from 1, that need it. Empty: the whole pitch."
    )


class PitchDraft(State):
    title: str = Field(min_length=1, max_length=80)
    idea: str = Field(min_length=1, max_length=LONGEST_TEXT)
    shape: str = Field(min_length=1, max_length=200)
    length: Seconds = Field(gt=0)
    formats: list[str] = Field(min_length=1)
    song: str | None = Field(None, max_length=200, description="The part of the song.")
    look: str = Field("", max_length=300)
    left_out: str = Field("", max_length=LONGEST_TEXT)
    unsure: str = Field("", max_length=LONGEST_TEXT)
    needs: list[Need] = Field(default_factory=list)
    mixes: list[int] = Field([], description="The pitches this one mixes.")
    storyboard: list[StoryShot] = Field(min_length=1, max_length=MAX_SHOTS)


PitchState = Literal["open", "chosen", "sent_back"]


class Pitch(PitchDraft):
    id: int
    actor: str
    at: AwareDatetime
    state: PitchState = "open"
    answer: str | None = None


class Pitches(State):
    pitches: list[Pitch] = Field(default_factory=list)


def _path(folder: Folder) -> Path:
    return project_folder(folder) / "pitches/pitches.json"


def _sheet_path(folder: Folder, number: int) -> Path:
    return project_folder(folder) / f"pitches/pitch-{number}.jpg"


def pitches(folder: Folder) -> list[Pitch]:
    path = _path(folder)
    return Pitches.load(path).pitches if path.exists() else []


@contextmanager
def _changed(folder: Folder) -> Iterator[list[Pitch]]:
    with locked(project_folder(folder) / "stamps/pitches.lock"):
        kept = pitches(folder)
        yield kept
        Pitches(pitches=kept).save(_path(folder))


def _parse(text: str) -> PitchDraft:
    try:
        return PitchDraft.model_validate_json(text)
    except ValidationError as error:
        first = error.errors()[0]
        place = ".".join(map(str, first["loc"])) or "the pitch"
        raise UserError(
            f"The pitch is wrong at {place}: {first['msg']}. Fix: pmag pitch add --help"
        ) from None


def _words(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for each in value.values():
            yield from _words(each)
    elif isinstance(value, list):
        for each in value:
            yield from _words(each)


def _needed(draft: PitchDraft, shot: int) -> bool:
    return any(not need.shots or shot in need.shots for need in draft.needs)


def _problems(folder: Folder, draft: PitchDraft, known: set[int]) -> Iterator[str]:
    for text in _words(draft.model_dump()):
        if text:
            try:
                checked_text(text, LONGEST_TEXT, "A text in a pitch")
            except UserError as error:
                yield str(error)
    files = {file.clip: file for file in clips(folder)}
    for number, shot in enumerate(draft.storyboard, 1):
        file = files.get(shot.clip)
        if file is None or not file.video:
            yield f"shot {number}: {shot.clip} isn't a clip. Fix: pick one of {', '.join(map(str, files))}"
        elif not shot.start < shot.end <= file.video.duration:
            yield (
                f"shot {number}: it must run from before its end to at most "
                f"{file.video.duration:.2f} s, the length of {shot.clip}. Fix: change start or end"
            )
        elif shot.still is not None and not shot.start <= shot.still <= shot.end:
            yield f"shot {number}: the still must be within the shot. Fix: change still"
        for tool in shot.tools:
            if not (
                tool in effects.EFFECTS
                or tool in transitions.TRANSITIONS
                or _needed(draft, number)
            ):
                yield (
                    f"shot {number}: there is no tool {tool!r}. Fix: use one from "
                    "pmag effects or pmag transitions, or say what is needed in needs"
                )
    for need in draft.needs:
        for number in need.shots:
            if not 1 <= number <= len(draft.storyboard):
                yield f"a need names shot {number}, and there are {len(draft.storyboard)}. Fix: change the shots of the need"
    for number in draft.mixes:
        if number not in known:
            yield f"there is no pitch {number} to mix. Fix: pmag pitch"


def _check(folder: Folder, draft: PitchDraft, known: set[int]) -> None:
    problems = list(_problems(folder, draft, known))
    if problems:
        raise UserError("; ".join(problems))
    check_formats(presets(folder), draft.formats)


def _captions(draft: PitchDraft) -> list[tuple[str, Seconds, str]]:
    return [
        (
            shot.clip,
            (shot.start + shot.end) / 2 if shot.still is None else shot.still,
            f"{shot.clip} {shot.start:g}-{shot.end:g}s",
        )
        for shot in draft.storyboard
    ]


def add_pitch(folder: Folder, text: str) -> tuple[Pitch, Path]:
    draft = _parse(text)
    _check(folder, draft, {each.id for each in pitches(folder)})
    with _changed(folder) as kept:
        number = max((each.id for each in kept), default=0) + 1
        sheet = storyboard_sheet(folder, _captions(draft), _sheet_path(folder, number))
        made = Pitch(
            **draft.model_dump(),
            id=number,
            actor=actor(),
            at=datetime.now().astimezone(),
        )
        kept.append(made)
    return made, sheet


def _find(kept: list[Pitch], number: int) -> Pitch:
    for each in kept:
        if each.id == number:
            return each
    raise UserError(f"There is no pitch {number}. Fix: pmag pitch")


def show_pitch(folder: Folder, number: int) -> tuple[Pitch, Path]:
    found = _find(pitches(folder), number)
    return found, share_sheet(folder, _sheet_path(folder, number))


def choose_pitch(folder: Folder, number: int) -> Pitch:
    with _changed(folder) as kept:
        found = _find(kept, number)
        for each in kept:
            if each.state == "chosen":
                each.state = "open"
        found.state, found.answer = "chosen", None
    return found


def send_back(folder: Folder, number: int, why: str | None) -> Pitch:
    answer = None if why is None else checked_text(why, LONGEST_TEXT, "An answer", minimum=1)
    with _changed(folder) as kept:
        found = _find(kept, number)
        found.state, found.answer = "sent_back", answer
    return found
