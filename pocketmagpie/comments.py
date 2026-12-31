from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import AwareDatetime, Field, ValidationError

from pocketmagpie.assemble import (
    BY_HAND_COMMAND,
    HISTORY,
    Clip,
    Edit,
    Head,
    Letter,
    Revision,
    asked_head,
    load_revision,
    reel_starts,
)
from pocketmagpie.draft_layers import WHOLE_VIDEO, layer_at_part
from pocketmagpie.edit import reel_length, starts_before_the_end
from pocketmagpie.effects import Use
from pocketmagpie.notes import checked_text
from pocketmagpie.presets import presets
from pocketmagpie.scan import library
from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    actor,
    frame_at,
    locked,
    refuse_claude,
    replace_file,
)
from pocketmagpie.taste import current_taste, taste_rows
from pocketmagpie.timing import clip_time

COMMENT_LENGTH = 1000
START_DECIMALS = 3


class Done(State):
    at: AwareDatetime
    note: str
    alternative: Letter | None = None
    revision: int | None = None


class Sort(State):
    at: AwareDatetime
    actor: str
    keep: bool
    tastes: list[str]

    @property
    def waits_for_claude(self) -> bool:
        return self.keep and self.actor != "claude"


class Comment(Head):
    id: int
    at: AwareDatetime
    actor: str
    start: float
    end: float | None = None
    text: str
    x: float | None = None
    y: float | None = None
    format: str | None = None
    done: Done | None = None
    sort: Sort | None = None
    liked: bool = Field(False, exclude_if=lambda liked: not liked)
    part: str | None = None
    about: str | None = None
    loved: bool = Field(False, exclude_if=lambda loved: not loved)

    @property
    def is_open(self) -> bool:
        return self.done is None and not self.liked

    @property
    def is_kept(self) -> bool:
        return self.sort is not None and self.sort.keep

    @property
    def to_learn(self) -> bool:
        return self.loved and self.sort is not None and self.sort.waits_for_claude


class Comments(State):
    next_id: int = 1
    comments: list[Comment] = Field(default_factory=list)

    def save(self, path: Path) -> None:
        text = self.model_dump_json(indent=2, exclude_none=True)
        replace_file(path, text.encode() + b"\n")


def _path(folder: Folder) -> Path:
    return folder.artifacts / "comments.json"


def _saved(folder: Folder) -> Comments:
    path = _path(folder)
    return Comments.load(path) if path.exists() else Comments()


def comments(folder: Folder) -> list[Comment]:
    return _saved(folder).comments


def _next_id(saved: Comments) -> int:
    return max([saved.next_id - 1, *(each.id for each in saved.comments)]) + 1


@contextmanager
def _changing(folder: Folder) -> Iterator[Comments]:
    with locked(folder.artifacts / "stamps/comments.lock"):
        saved = _saved(folder)
        saved.next_id = _next_id(saved)
        yield saved
        saved.next_id = _next_id(saved)
        saved.save(_path(folder))


@contextmanager
def _changed(folder: Folder) -> Iterator[list[Comment]]:
    with _changing(folder) as saved:
        yield saved.comments


def _find(found: list[Comment], number: int) -> Comment:
    for comment in found:
        if comment.id == number:
            return comment
    raise UserError(f"There is no comment {number}. Fix: pmag comments")


def _watched(folder: Folder, revision: int | None, alternative: str | None) -> Revision:
    return load_revision(folder, asked_head(folder, revision, alternative))


class Spot(NamedTuple):
    x: float
    y: float
    format: str | None


def _checked_spot(folder: Folder, cut: Revision, spot: Spot) -> Spot:
    if not (0 <= spot.x <= 1 and 0 <= spot.y <= 1):
        raise UserError(
            "A spot is parts of the picture from 0 to 1. Fix: --x 0 is the left edge "
            "and --y 0 the top"
        )
    found = presets(folder)
    format_ = spot.format or (cut.settings.formats or found.defaults.formats)[0]
    if format_ not in found.formats:
        raise UserError(f"There is no format {format_!r}. Fix: pmag sizes")
    return Spot(round(spot.x, 4) + 0.0, round(spot.y, 4) + 0.0, format_)


def _frame_start(start: float, length: float, fps: float) -> float:
    rounded_off = 0.5 * 10**-START_DECIMALS
    frame = min(int((start + rounded_off) * fps), frame_at(length, fps) - 1)
    return frame / fps


def add_comment(
    folder: Folder,
    text: str,
    start: float,
    end: float | None = None,
    revision: int | None = None,
    alternative: str | None = None,
    spot: tuple[float, float, str | None] | None = None,
    liked: bool = False,
    part: str | None = None,
    loved: bool = False,
    replaces: int | None = None,
) -> Comment:
    if replaces is not None:
        _refuse_claude_to_remove()
    if spot and (end is not None or part == WHOLE_VIDEO):
        raise UserError(
            "A spot is at one moment. Fix: leave out --to or --part whole_video"
        )
    cut = _watched(folder, revision, alternative)
    length = sum(clip.length for clip in cut.clips)
    if part == WHOLE_VIDEO:
        start, end = 0, length
    about = None if part is None else layer_at_part(folder, cut, part).name
    liked = liked or loved
    last = start if end is None else end
    if not 0 <= start <= last <= length:
        raise UserError(
            f"The reel runs from 0 to {length:.2f} s. Fix: choose a time inside it, "
            "and --to after --at"
        )
    placed = spot and _checked_spot(folder, cut, Spot(*spot))
    if placed:
        assert placed.format
        fps = presets(folder).formats[placed.format].fps
        start = _frame_start(start, length, fps)
    with _changing(folder) as saved:
        replaced = None if replaces is None else _find(saved.comments, replaces)
        made = Comment(
            id=saved.next_id,
            at=datetime.now().astimezone(),
            actor=actor(),
            alternative=cut.alternative,
            revision=cut.revision,
            start=round(start, START_DECIMALS),
            end=None if end is None else round(end, START_DECIMALS),
            text=checked_text(text, COMMENT_LENGTH, "A comment", minimum=1),
            liked=liked,
            part=part,
            about=about,
            loved=loved,
            **(placed._asdict() if placed else {}),
        )
        if liked:
            is_stopped = replaced and replaced.liked and not replaced.is_kept
            _set_keep(made, not is_stopped)
        if replaced:
            _carry_over_tastes(replaced, made)
            saved.comments.remove(replaced)
        saved.comments.append(made)
    return made


def _carry_over_tastes(replaced: Comment, made: Comment) -> None:
    tastes = live_tastes(replaced.sort.tastes) if replaced.sort else []
    if not tastes:
        return
    if made.sort is None:
        _set_keep(made, replaced.is_kept)
    assert made.sort
    made.sort.tastes = tastes


def _made_at(folder: Folder, head: Head) -> datetime | None:
    return min(
        (
            each.at
            for each in Edit.load_lines(folder.artifacts / HISTORY)
            if (each.alternative, each.revision) == (head.alternative, head.revision)
        ),
        default=None,
    )


def _require_new_edit(number: int, made: datetime | None, commented: datetime) -> None:
    if made is None:
        raise UserError(
            f"The edit history cannot show a new edit since comment {number} "
            "was made. Fix: ask the user to mark it done"
        )
    if made <= commented:
        raise UserError(
            f"Nothing changed since comment {number} was made. Fix: make "
            "the change with pmag edit or pmag build first; a comment "
            "that needs no change stays open"
        )


def finish_comment(folder: Folder, number: int, note: str) -> Comment:
    checked = checked_text(note, COMMENT_LENGTH, "A note on what changed", minimum=1)
    with _changed(folder) as found:
        comment = _find(found, number)
        if comment.liked:
            raise UserError(
                f"Comment {number} is liked, so it asks for no change. "
                f"Fix: pmag comments --reopen {number} first"
            )
        head = load_revision(folder)
        if actor() == "claude":
            _require_new_edit(number, _made_at(folder, head), comment.at)
        comment.done = Done(
            at=datetime.now().astimezone(),
            note=checked,
            alternative=head.alternative,
            revision=head.revision,
        )
        return comment


def reopen_comment(folder: Folder, number: int) -> Comment:
    with _changed(folder) as found:
        comment = _find(found, number)
        if comment.liked:
            _set_keep(comment, False)
        comment.done, comment.liked, comment.loved = None, False, False
        return comment


def _refuse_claude_to_remove() -> None:
    refuse_claude("Only the user removes a comment. Fix: ask them to do it in the app")


def remove_comment(folder: Folder, number: int) -> None:
    _refuse_claude_to_remove()
    with _changed(folder) as found:
        found.remove(_find(found, number))


def like_comment(folder: Folder, number: int) -> Comment:
    with _changed(folder) as found:
        comment = _find(found, number)
        comment.liked, comment.done = True, None
        _set_keep(comment, True)
        return comment


def checked_tastes(tastes: list[str]) -> list[str]:
    known = {row["id"] for row in taste_rows([])}
    for each in tastes:
        if each not in known:
            raise UserError(
                f"There is no taste note {each}. Fix: keep it first with pmag taste add"
            )
    return list(dict.fromkeys(tastes))


def sort_comment(
    folder: Folder, number: int, *, keep: bool, tastes: list[str]
) -> Comment:
    with _changed(folder) as found:
        comment = _find(found, number)
        comment.sort = Sort(
            at=datetime.now().astimezone(),
            actor=actor(),
            keep=keep,
            tastes=checked_tastes(tastes),
        )
        return comment


def sorted_since(folder: Folder, when: datetime) -> list[int]:
    return [each.id for each in comments(folder) if each.sort and each.sort.at > when]


def live_tastes(ids: list[str]) -> list[str]:
    live = (current_taste(each) for each in ids)
    return list(dict.fromkeys(each for each in live if each))


def _set_keep(comment: Comment, keep: bool) -> None:
    if comment.sort is None:
        comment.sort = Sort(
            at=datetime.now().astimezone(), actor=actor(), keep=keep, tastes=[]
        )
    else:
        comment.sort.keep = keep
        comment.sort.tastes = live_tastes(comment.sort.tastes)


def keep_comment(folder: Folder, number: int, keep: bool) -> Comment:
    with _changed(folder) as found:
        comment = _find(found, number)
        _set_keep(comment, keep)
        return comment


CLIP_EDGE_SECONDS = 1e-3
SAME_PART_SECONDS = 0.01


class Replaced(NamedTuple):
    before: Head
    clips: dict[int, Clip]
    words: set[str]

    def has_shot(self, cut: Revision, number: int) -> bool:
        if _is_same(cut, self.before):
            return number in self.clips
        shot = cut.clips[number - 1]
        return any(
            shot.file == each.file
            and abs(shot.in_ - each.in_) <= SAME_PART_SECONDS
            and abs(shot.out - each.out) <= SAME_PART_SECONDS
            for each in self.clips.values()
        )


def _is_same(one: Head, other: Head) -> bool:
    return (one.alternative, one.revision) == (other.alternative, other.revision)


def replaced_by_hand(before: Revision, after: Revision) -> Replaced:
    return Replaced(
        before,
        {
            number: old
            for number, (old, new) in enumerate(
                zip(before.clips, after.clips, strict=True), 1
            )
            if (old.file, old.in_) != (new.file, new.in_)
        },
        _words_in(before.effects) - _words_in(after.effects),
    )


def _words_in(uses: list[Use]) -> set[str]:
    return {use.settings["words"] for use in uses if use.effect == "text"}


def close_replaced(folder: Folder, replaced: Replaced) -> None:
    for comment in comments(folder):
        if comment.is_open and _is_only_about(folder, comment, replaced):
            finish_comment(folder, comment.id, "You changed this yourself.")


def _is_only_about(folder: Folder, comment: Comment, replaced: Replaced) -> bool:
    try:
        cut = load_revision(folder, comment)
    except UserError:
        return False
    if comment.part is None:
        end = comment.start if comment.end is None else comment.end
        return comment.x is None and any(
            replaced.has_shot(cut, number)
            for number, (clip, start) in enumerate(reel_starts(cut.clips), 1)
            if abs(comment.start - start) <= SAME_PART_SECONDS
            and abs(end - start - clip.length) <= SAME_PART_SECONDS
        )
    name, _, number = comment.part.partition("/")
    if name == "clips" and number.isdecimal():
        return replaced.has_shot(cut, int(number))
    return bool(replaced.words & _words_in(_effects_about(folder, cut, comment)))


def _effects_about(folder: Folder, cut: Revision, comment: Comment) -> list[Use]:
    fps, total = presets(folder).defaults.fps, reel_length(cut)
    printed = [
        use for use in cut.effects if starts_before_the_end(use.from_, total, fps)
    ]
    if comment.part:
        name, _, number = comment.part.partition("/")
        return printed[int(number) - 1 : int(number)] if name == "effects" else []
    end = comment.start if comment.end is None else comment.end
    return [use for use in printed if use.from_ <= end and comment.start < use.to]


def _was_changed_by_hand(folder: Folder, cut: Revision, comment: Comment) -> bool:
    if comment.part == WHOLE_VIDEO:
        return False
    end = comment.start if comment.end is None else comment.end
    name, *number = (comment.part or "").split("/")
    shots = [clip.slot for clip, _ in _clips_under(cut.clips, comment.start, end)]
    if name:
        shots = [int(number[0])] if name == "clips" else []
    words = _words_in(_effects_about(folder, cut, comment))
    return any(
        replaced.words & words or any(replaced.has_shot(cut, shot) for shot in shots)
        for replaced in _replaced_since(folder, comment)
    )


def _replaced_since(folder: Folder, noted: Head) -> Iterator[Replaced]:
    history = Edit.load_lines(folder.artifacts / HISTORY)
    if not any(line.command == BY_HAND_COMMAND for line in history):
        return
    after = load_revision(folder)
    while (
        after.alternative == noted.alternative
        and after.revision > noted.revision
        and after.parent is not None
    ):
        parent = Head(alternative=after.alternative, revision=after.parent)
        before = load_revision(folder, parent)
        if after.command == BY_HAND_COMMAND:
            yield replaced_by_hand(before, after)
        after = before


def _clip_ids(folder: Folder) -> dict[str, str | None]:
    try:
        return {
            file.id: file.clip for file in library(folder).files if not file.missing
        }
    except (UserError, OSError, ValidationError):
        return {}


def _clips_under(
    clips: list[Clip], start: float, end: float
) -> Iterator[tuple[Clip, float]]:
    for clip, first in reel_starts(clips):
        starts_in_time = first <= max(
            end - CLIP_EDGE_SECONDS, start + CLIP_EDGE_SECONDS
        )
        ends_after = start + CLIP_EDGE_SECONDS < first + clip.length
        if starts_in_time and (ends_after or clip is clips[-1]):
            yield clip, first


def describe(folder: Folder, comment: Comment) -> dict[str, Any]:
    try:
        cut = load_revision(folder, comment)
    except UserError:
        cut = None
    clips = cut.clips if cut else []
    ids = _clip_ids(folder)
    end = comment.start if comment.end is None else comment.end
    under = (
        [] if comment.part == WHOLE_VIDEO else _clips_under(clips, comment.start, end)
    )
    found = [
        {
            "slot": clip.slot,
            "shot": clip.shot,
            "clip": ids.get(clip.file),
            "second": round(
                clip.in_ + clip_time(clip.speed, max(comment.start, first) - first), 3
            ),
        }
        for clip, first in under
    ]
    shown = comment.model_dump(mode="json") | {
        "clips": found,
        "to_learn": comment.to_learn,
    }
    if comment.sort:
        shown["sort"]["tastes"] = live_tastes(comment.sort.tastes)
    if comment.is_open and cut and _was_changed_by_hand(folder, cut, comment):
        shown["changed_by_hand"] = True
    return shown
