from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, Field

from pocketmagpie.assemble import Head, load_revision, reel_starts
from pocketmagpie.project import project_folder
from pocketmagpie.scan import library
from pocketmagpie.state import Folder, State, UserError, actor, locked
from pocketmagpie.timing import clip_time


class Done(State):
    at: AwareDatetime
    note: str


class Comment(Head):
    id: int
    at: AwareDatetime
    actor: str
    start: float
    end: float | None = None
    text: str
    done: Done | None = None


class Comments(State):
    comments: list[Comment] = Field(default_factory=list)


def _path(folder: Folder) -> Path:
    return project_folder(folder) / "comments.json"


def comments(folder: Folder) -> list[Comment]:
    path = _path(folder)
    return Comments.load(path).comments if path.exists() else []


@contextmanager
def _changed(folder: Folder) -> Iterator[list[Comment]]:
    with locked(project_folder(folder) / "stamps/comments.lock"):
        found = comments(folder)
        yield found
        Comments(comments=found).save(_path(folder))


def _words(text: str) -> str:
    if not 0 < len(text.strip()) <= 1000:
        raise UserError("Write something, in at most 1000 characters.")
    return text.strip()


def add_comment(
    folder: Folder,
    text: str,
    start: float,
    end: float | None = None,
    revision: int | None = None,
    alternative: str | None = None,
) -> Comment:
    if alternative not in (None, "a", "b", "c") or (alternative and revision is None):
        raise UserError("Say which revision, and as alternative a, b or c.")
    if revision is None:
        cut = load_revision(folder)
    else:
        head = Head.model_validate(
            {"alternative": alternative or "a", "revision": revision}
        )
        cut = load_revision(folder, head)
    length = sum(clip.length for clip in cut.clips)
    last = start if end is None else end
    if not 0 <= start <= last <= length:
        raise UserError(f"The reel runs from 0 to {length:.2f} s.")
    with _changed(folder) as found:
        made = Comment(
            id=max((each.id for each in found), default=0) + 1,
            at=datetime.now().astimezone(),
            actor=actor(),
            alternative=cut.alternative,
            revision=cut.revision,
            start=round(start, 3),
            end=None if end is None else round(end, 3),
            text=_words(text),
        )
        found.append(made)
    return made


def finish_comment(folder: Folder, number: int, note: str) -> Comment:
    return _mark(folder, number, _words(note))


def reopen_comment(folder: Folder, number: int) -> Comment:
    return _mark(folder, number, None)


def _mark(folder: Folder, number: int, note: str | None) -> Comment:
    with _changed(folder) as found:
        for comment in found:
            if comment.id == number:
                now = datetime.now().astimezone()
                comment.done = None if note is None else Done(at=now, note=note)
                return comment
        raise UserError(f"There is no comment {number}. Fix: pmag comments")


def describe(folder: Folder, comment: Comment) -> dict[str, Any]:
    head = Head(alternative=comment.alternative, revision=comment.revision)
    try:
        clips = load_revision(folder, head).clips
    except UserError:
        clips = []
    ids = {file.id: file.clip for file in library(folder).files if not file.missing}
    end = comment.start if comment.end is None else comment.end
    found = []
    for clip, first in reel_starts(clips):
        # A part that ends where a clip starts isn't about that clip.
        reaches = first <= max(end - 1e-3, comment.start)
        if reaches and (comment.start < first + clip.length or clip is clips[-1]):
            inside = max(comment.start, first) - first
            found.append(
                {
                    "slot": clip.slot,
                    "shot": clip.shot,
                    "clip": ids.get(clip.file),
                    "second": round(clip.in_ + clip_time(clip.speed, inside), 3),
                }
            )
    return comment.model_dump(mode="json") | {"clips": found}
