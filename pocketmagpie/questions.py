import fcntl
import os
import re
import secrets
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, Field, field_validator, model_validator

from pocketmagpie.notes import checked_text
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    locked,
    refuse_links,
)

LONGEST_ASK = 200
LONGEST_DETAIL = 600
LONGEST_LABEL = 60
LONGEST_OPTION_DETAIL = 200
LONGEST_CAPTION = 80
LONGEST_WORDS = 1000
MOST_SHOWN = 6
MOST_SHOWN_PER_OPTION = 3
FEWEST_OPTIONS = 2
MOST_OPTIONS = 8
MOST_COLOURS = 8
LONGEST_WAIT_SECONDS = 540
WAIT_POLL_SECONDS = 0.5
SOURCES = (
    "edit",
    "clip",
    "draft",
    "reference",
    "technique",
    "sample",
    "sound",
    "song",
    "colours",
    "effect",
)
OTHER_LABEL = re.compile(
    r"(others?|none( of (these|those|them|the above|the options))?|something else"
    r"|neither( of (these|them))?)"
)

HexColour = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class Shown(State):
    edit: dict[str, Any] | None = None
    clip: str | None = None
    draft: str | None = None
    reference: str | None = None
    technique: str | None = None
    sample: str | None = None
    effect: str | None = None
    sound: str | None = None
    song: Literal[True] | None = None
    colours: list[HexColour] | None = Field(
        default=None, min_length=1, max_length=MOST_COLOURS
    )
    caption: str | None = Field(default=None, max_length=LONGEST_CAPTION)
    at: Seconds | None = Field(default=None, ge=0)
    from_: Seconds | None = Field(default=None, alias="from", ge=0)
    to: Seconds | None = Field(default=None, gt=0)

    @property
    def source(self) -> str:
        return next(name for name in SOURCES if getattr(self, name) is not None)

    @model_validator(mode="after")
    def _one_source_and_its_times(self) -> Self:
        named = [name for name in SOURCES if getattr(self, name) is not None]
        if len(named) != 1:
            raise ValueError(
                f"each picture shows one of {', '.join(SOURCES)}. Fix: give exactly one"
            )
        stretch = self.from_ is not None or self.to is not None
        if stretch and (self.from_ is None or self.to is None or self.to <= self.from_):
            raise ValueError(
                "a stretch needs from and a later to. Fix: give both, or neither"
            )
        if stretch and self.at is not None:
            raise ValueError(
                "at is a still and from and to a stretch. Fix: give one of them"
            )
        source = named[0]
        if source in ("colours", "technique", "sample", "effect") and (
            stretch or self.at is not None
        ):
            raise ValueError(f"{source} takes no times. Fix: leave out at, from and to")
        if source == "sound" and self.at is not None:
            raise ValueError("a sound has no still. Fix: leave out at")
        if source == "song" and not stretch:
            raise ValueError("song needs a stretch. Fix: give from and to")
        return self


class Option(State):
    label: str = Field(min_length=1, max_length=LONGEST_LABEL)
    detail: str | None = Field(default=None, max_length=LONGEST_OPTION_DETAIL)
    show: list[Shown] = Field(default_factory=list, max_length=MOST_SHOWN_PER_OPTION)

    @field_validator("label")
    @classmethod
    def _not_other(cls, label: str) -> str:
        words = " ".join(re.sub(r"\(.*?\)|[^a-z ]", " ", label.casefold()).split())
        if OTHER_LABEL.fullmatch(words):
            raise ValueError(
                "the page always adds Other itself. Fix: leave that option out"
            )
        return label


class QuestionDraft(State):
    ask: str = Field(min_length=1, max_length=LONGEST_ASK)
    detail: str | None = Field(default=None, max_length=LONGEST_DETAIL)
    show: list[Shown] = Field(default_factory=list, max_length=MOST_SHOWN)
    options: list[Option] = Field(default_factory=list, max_length=MOST_OPTIONS)
    several: bool = Field(default=False, strict=True)
    edit: dict[str, Any] | None = None
    format: str | None = None

    @field_validator("options")
    @classmethod
    def _none_or_a_choice(cls, options: list[Option]) -> list[Option]:
        if options and len(options) < FEWEST_OPTIONS:
            raise ValueError(
                f"one option is no choice. Fix: give {FEWEST_OPTIONS} to "
                f"{MOST_OPTIONS}, or none for an open question"
            )
        return options


class Answer(State):
    picked: list[int] = Field(default_factory=list)
    words: str | None = Field(default=None, max_length=LONGEST_WORDS)
    actor: str
    at: AwareDatetime


class Media(State):
    kind: Literal["picture", "video", "sound", "colours"]
    file: str | None = Field(default=None, pattern=r"^[0-9]+\.(jpg|mp4|m4a)$")
    caption: str | None = None
    colours: list[HexColour] | None = None
    is_effect_example: bool = False


class QuestionMedia(State):
    folder: str = Field(
        default_factory=lambda: secrets.token_hex(6), pattern=r"^[0-9a-f]{12}$"
    )
    show: list[Media] = Field(default_factory=list)
    options: list[list[Media]] = Field(default_factory=list)


class Question(QuestionDraft):
    id: int
    actor: str
    at: AwareDatetime
    state: Literal["open", "answered", "withdrawn"] = "open"
    answer: Answer | None = None
    read: bool = False
    media: QuestionMedia

    @property
    def unread(self) -> bool:
        return self.state == "answered" and not self.read


class Questions(State):
    questions: list[Question] = Field([])


class Waiting(State):
    open: list[int]
    answers_to_read: list[int]


def _path(folder: Folder) -> Path:
    return folder.artifacts / "questions.json"


def questions(folder: Folder) -> list[Question]:
    path = _path(folder)
    return Questions.load(path).questions if path.exists() else []


@contextmanager
def _changed(folder: Folder) -> Iterator[list[Question]]:
    with locked(folder.artifacts / "stamps/questions.lock"):
        kept = questions(folder)
        yield kept
        Questions(questions=kept).save(_path(folder))


def _among(kept: list[Question], id_: int) -> Question:
    found = next((each for each in kept if each.id == id_), None)
    if found is None:
        raise UserError(f"There is no question {id_}. Fix: pmag questions list --all")
    return found


def question(folder: Folder, id_: int) -> Question:
    return _among(questions(folder), id_)


def media_folder(folder: Folder) -> Path:
    return folder.state / "cache/questions"


def media_path(folder: Folder, media: QuestionMedia, file: str) -> Path:
    return media_folder(folder) / media.folder / file


def saved_media(folder: Folder, place: str, name: str) -> Path | None:
    for found in questions(folder):
        media = found.media
        every = [*media.show, *(one for shown in media.options for one in shown)]
        if media.folder == place and any(each.file == name for each in every):
            return media_path(folder, media, name)
    return None


def add_question(
    folder: Folder, draft: QuestionDraft, media: QuestionMedia, made: Path
) -> Question:
    with _changed(folder) as kept:
        id_ = max((each.id for each in kept), default=0) + 1
        place = media_folder(folder) / media.folder
        refuse_links(place)
        made.rename(place)
        added = Question(
            **dict(draft),
            id=id_,
            actor=actor(),
            at=datetime.now().astimezone(),
            media=media,
        )
        kept.append(added)
    return added


def _one_line(words: str) -> str:
    return " ".join(words.split())


def _still_open(found: Question) -> None:
    if found.state != "open":
        raise UserError(
            f"Question {found.id} is already {found.state}. Fix: ask a new one with "
            "pmag ask"
        )


def answer_question(
    folder: Folder,
    id_: int,
    picked: list[int],
    words: str | None,
    key: str | None = None,
) -> Question:
    said = _one_line(words or "")
    checked = checked_text(said, LONGEST_WORDS, "The answer") if said else None
    chosen = sorted(set(picked))
    with _changed(folder) as kept:
        found = _among(kept, id_)
        if key is not None and key != found.media.folder:
            raise UserError(
                "That question is no longer on the page. Fix: reload the page"
            )
        _still_open(found)
        if not chosen and not checked:
            raise UserError("An answer is empty. Fix: pick an option, or give words")
        if unknown := [n for n in chosen if not 1 <= n <= len(found.options)]:
            numbers = f"1 to {len(found.options)}" if found.options else "none"
            raise UserError(
                f"Question {id_} has no option {unknown[0]}. Its options are "
                f"{numbers}. Fix: pick one of them, or give words"
            )
        if len(chosen) > 1 and not found.several:
            raise UserError(f"Question {id_} takes one pick. Fix: pick one")
        found.answer = Answer(
            picked=chosen,
            words=checked,
            actor=actor(),
            at=datetime.now().astimezone(),
        )
        found.state = "answered"
        found.read = actor() == "claude"
    return found


def withdraw_question(folder: Folder, id_: int) -> Question:
    with _changed(folder) as kept:
        found = _among(kept, id_)
        _still_open(found)
        found.state = "withdrawn"
    return found


def mark_read(folder: Folder, found: list[Question]) -> None:
    unread = {each.id for each in found if each.unread}
    if actor() != "claude" or not unread:
        return
    with _changed(folder) as kept:
        for each in kept:
            if each.id in unread:
                each.read = True


def waiting(kept: list[Question]) -> Waiting | None:
    found = Waiting(
        open=[each.id for each in kept if each.state == "open"],
        answers_to_read=[each.id for each in kept if each.unread],
    )
    return found if found.open or found.answers_to_read else None


def wait_lock(folder: Folder, id_: int) -> Path:
    return folder.artifacts / f"stamps/question-{id_}.wait"


def _telling_that_claude_waits(
    folder: Folder, id_: int
) -> AbstractContextManager[None]:
    if actor() != "claude":
        return nullcontext()
    return locked(wait_lock(folder, id_), kind=fcntl.LOCK_SH)


def wait_for(folder: Folder, id_: int, seconds: float, parent: int) -> Question:
    end = time.monotonic() + seconds
    found = question(folder, id_)
    if found.state == "open" and seconds > 0:
        with _telling_that_claude_waits(folder, id_):
            while (
                found.state == "open"
                and time.monotonic() < end
                and os.getppid() == parent
            ):
                time.sleep(WAIT_POLL_SECONDS)
                found = question(folder, id_)
        if os.getppid() != parent:
            raise UserError(
                "Stopped waiting, because the program that asked has gone. Fix: "
                "pmag questions --json"
            )
        found = question(folder, id_)
    return found


def _picked(found: Question, number: int) -> dict[str, Any]:
    option = found.options[number - 1]
    picked: dict[str, Any] = {"number": number, "label": option.label}
    if effect := next((each.effect for each in option.show if each.effect), None):
        picked["effect"] = effect
    return picked


def row(found: Question) -> dict[str, Any]:
    shown: dict[str, Any] = {
        "id": found.id,
        "ask": found.ask,
        "state": found.state,
        "actor": found.actor,
    }
    if said := found.answer:
        shown["answer"] = {
            "picked": [_picked(found, number) for number in said.picked],
            "words": said.words,
            "actor": said.actor,
            "at": said.at.isoformat(),
        }
    return shown
