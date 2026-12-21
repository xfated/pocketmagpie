import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import AwareDatetime, Field

from pocketmagpie.assemble import Head, Letter, Revision, revision_path
from pocketmagpie.notes import checked_text
from pocketmagpie.pitches import LONGEST_TEXT
from pocketmagpie.project import project_folder
from pocketmagpie.render import rendered
from pocketmagpie.state import Folder, State, UserError, actor, locked

LONGEST_DIFFERS = 60
LONGEST_DOES = 200
DRAFT = re.compile(r"(\d+)([abc]?)")


class Side(State):
    alternative: Letter
    revision: int
    does: str = Field(min_length=1, max_length=LONGEST_DOES)


class Variant(State):
    id: int
    pitch: int | None
    differs: str = Field(min_length=1, max_length=LONGEST_DIFFERS)
    sides: list[Side] = Field(min_length=2, max_length=2)
    actor: str
    at: AwareDatetime
    picked: Literal[1, 2] | None = None
    why: str | None = Field(default=None, max_length=LONGEST_TEXT)


class Variants(State):
    variants: list[Variant] = Field([])


def _path(folder: Folder) -> Path:
    return project_folder(folder) / "variants.json"


def variants(folder: Folder) -> list[Variant]:
    path = _path(folder)
    return Variants.load(path).variants if path.exists() else []


@contextmanager
def _changed(folder: Folder) -> Iterator[list[Variant]]:
    with locked(project_folder(folder) / "stamps/variants.lock"):
        kept = variants(folder)
        yield kept
        Variants(variants=kept).save(_path(folder))


def _head(label: str) -> Head:
    found = DRAFT.fullmatch(label)
    if not found:
        raise UserError(
            f"{label!r} isn't a draft. Fix: name it as the app does, such as 5 "
            "for revision 5 of a, or 2b for revision 2 of b"
        )
    return Head.model_validate(
        {"alternative": found[2] or "a", "revision": int(found[1])}
    )


def _revision(folder: Folder, label: str) -> tuple[Head, Revision]:
    head = _head(label)
    if not revision_path(folder, head).exists():
        raise UserError(
            f"There is no draft {label}. Fix: use the number of a draft in the app, "
            "such as 5 or 2b"
        )
    return head, Revision.load(revision_path(folder, head))


def _has_draft(folder: Folder, head: Head, label: str) -> None:
    drafts = (video for video in rendered(folder, None).values() if not video.final)
    if not any(
        (video.revision, video.alternative) == (head.revision, head.alternative)
        for video in drafts
    ):
        raise UserError(
            f"Draft {label} has no video. Fix: render it with pmag render --draft"
        )


def add_variant(
    folder: Folder,
    differs: str,
    first: str,
    first_does: str,
    second: str,
    second_does: str,
) -> Variant:
    differs = checked_text(differs, LONGEST_DIFFERS, "What differs", minimum=1)
    does = [
        checked_text(text, LONGEST_DOES, "What a side does", minimum=1)
        for text in (first_does, second_does)
    ]
    found = [_revision(folder, label) for label in (first, second)]
    if found[0][0] == found[1][0]:
        raise UserError(f"Both sides are draft {first}. Fix: name two different drafts")
    for (head, _), label in zip(found, (first, second), strict=True):
        _has_draft(folder, head, label)
    pitch = found[0][1].pitch
    if pitch != found[1][1].pitch:
        raise UserError(
            "Variants compare two drafts of one pitch. Fix: name two drafts made "
            "while the same pitch was chosen"
        )
    sides = [
        Side(alternative=head.alternative, revision=head.revision, does=text)
        for (head, _), text in zip(found, does, strict=True)
    ]
    with _changed(folder) as kept:
        made = Variant(
            id=max((each.id for each in kept), default=0) + 1,
            pitch=pitch,
            differs=differs,
            sides=sides,
            actor=actor(),
            at=datetime.now().astimezone(),
        )
        kept.append(made)
    return made


def pick_variant(folder: Folder, id: int, side: int, why: str | None) -> Variant:
    if side not in (1, 2):
        raise UserError("The side is 1 or 2. Fix: pick 1 or 2")
    picked: Literal[1, 2] = 1 if side == 1 else 2
    words = (
        None if why is None else checked_text(why, LONGEST_TEXT, "The words", minimum=1)
    )
    with _changed(folder) as kept:
        found = next((each for each in kept if each.id == id), None)
        if found is None:
            raise UserError(f"There is no variant {id}. Fix: pmag variant list")
        found.picked, found.why = picked, words
    return found
