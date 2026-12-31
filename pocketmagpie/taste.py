import re
from collections.abc import Sequence
from contextlib import AbstractContextManager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal, NamedTuple, get_args

from pydantic import AwareDatetime, Field

from pocketmagpie.notes import checked_text
from pocketmagpie.state import State, UserError, actor, config_path, locked

TASTE_LENGTH = 300
MAX_TASTES = 100
VIDEO_TYPE_LENGTH = 40
MAX_VIDEO_TYPES = 10
VIDEO_TYPES = (
    "Cinematic",
    "Fast and fun",
    "Morning to night",
    "All about us",
    "Soft memories",
    "The funny side",
    "Food and details",
)

Kind = Literal["like", "dislike", "habit"]
KINDS: tuple[Kind, ...] = get_args(Kind)


Topic = Literal["story", "pacing", "shots", "text", "sound", "look", "effects", "other"]
TOPICS: tuple[Topic, ...] = get_args(Topic)
SOURCE_LENGTH = 120
ABOUT_LENGTH = 400
QUESTION_LENGTH = 200
MAX_GUESSES = 10
REMOVED_KEPT_DAYS = 30


class Taste(State):
    id: str
    kind: Kind
    text: str
    actor: str
    at: AwareDatetime
    topic: Topic = "other"
    video_types: list[str] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )
    source: str | None = None
    said_at: AwareDatetime | None = None
    changed_at: AwareDatetime | None = None
    changed_by: str | None = None


class Guess(State):
    id: str
    question: str
    kind: Kind
    topic: Topic
    text: str


class RemovedNote(State):
    note: Taste
    at: AwareDatetime
    replaced_by: str | None = None
    replacement_was_new: bool = False


class Tastes(State):
    next_number: int = 1
    tastes: list[Taste] = Field(default_factory=list)
    replaced: dict[str, str] = Field(default_factory=dict)
    removed: dict[str, AwareDatetime] = Field(default_factory=dict)
    about: str = Field(default="", exclude_if=lambda about: not about)
    next_guess: int = Field(default=1, exclude_if=lambda number: number == 1)
    unsure: list[Guess] = Field(default_factory=list, exclude_if=lambda all_: not all_)
    dropped: list[str] = Field(default_factory=list, exclude_if=lambda all_: not all_)
    removed_notes: list[RemovedNote] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )


class Undone(NamedTuple):
    back: list[Taste]
    gone: str | None


class NotCompared(UserError):
    def __init__(self, notes: list[Taste]) -> None:
        super().__init__("Not kept yet. Fix: compare it with the notes there are")
        self.notes = notes


class Added(NamedTuple):
    made: Taste
    replaced: list[str]


def _path() -> Path:
    return config_path().with_name("taste.json")


def _saved() -> Tastes:
    saved = Tastes.load(_path()) if _path().exists() else Tastes()
    oldest = datetime.now().astimezone() - timedelta(days=REMOVED_KEPT_DAYS)
    saved.removed_notes = [each for each in saved.removed_notes if each.at > oldest]
    return saved


def _lock() -> AbstractContextManager[None]:
    return locked(_path().with_suffix(".lock"))


def _checked_choices[Choice: str](
    values: Sequence[str], known: tuple[Choice, ...], message: str
) -> list[Choice]:
    checked: list[Choice] = []
    for value in values:
        match = next((each for each in known if each == value), None)
        if match is None:
            raise UserError(message)
        checked.append(match)
    return checked


def _checked_kinds(kinds: Sequence[str]) -> list[Kind]:
    message = f"Taste is one of {', '.join(KINDS)}. Fix: pick one with --kind"
    return _checked_choices(kinds, KINDS, message)


def _checked_topics(topics: Sequence[str]) -> list[Topic]:
    message = f"Taste topic is one of {', '.join(TOPICS)}. Fix: pick one with --topic"
    return _checked_choices(topics, TOPICS, message)


def _one_kind(kind: str) -> Kind:
    return _checked_kinds([kind])[0]


def _one_topic(topic: str) -> Topic:
    return _checked_topics([topic])[0]


def _checked_source(source: str | None) -> str | None:
    if source is None:
        return None
    return checked_text(source, SOURCE_LENGTH, "A source", minimum=1)


def _checked_type_count(video_types: list[str]) -> list[str]:
    if len(video_types) > MAX_VIDEO_TYPES:
        raise UserError(
            f"There are at most {MAX_VIDEO_TYPES} video types. Fix: name fewer with "
            "--video-type, or none when it holds for every video"
        )
    return video_types


def type_set(video_types: list[str]) -> set[str]:
    return {each.casefold() for each in video_types}


def checked_video_types(video_types: Sequence[str]) -> list[str]:
    checked = [
        checked_text(each, VIDEO_TYPE_LENGTH, "A video type", minimum=1)
        for each in video_types
    ]
    if len(type_set(checked)) < len(checked):
        raise UserError("A video type is named twice. Fix: give each --video-type once")
    return _checked_type_count(checked)


def _all_video_types(notes: list[Taste]) -> list[str]:
    if not all(note.video_types for note in notes):
        return []
    by_name: dict[str, str] = {}
    for note in notes:
        for each in note.video_types:
            by_name.setdefault(each.casefold(), each)
    return _checked_type_count(list(by_name.values()))


def _set_video_types(note: Taste, video_types: list[str], now: datetime) -> None:
    if type_set(note.video_types) == type_set(video_types):
        return
    note.video_types = video_types
    note.said_at = note.changed_at = now
    note.changed_by = actor()


def _unknown(id: str) -> UserError:
    what = f"taste note {id}" if re.fullmatch(r"t\d+", id) else "such note"
    return UserError(f"There is no {what}. Fix: pmag taste list")


def _found(saved: Tastes, id: str) -> Taste:
    for each in saved.tastes:
        if each.id == id:
            return each
    raise _unknown(id)


def _next_number(saved: Tastes) -> int:
    numbers = [int(each.id[1:]) for each in saved.tastes]
    return max([saved.next_number - 1, *numbers]) + 1


def _other_with_text(saved: Tastes, text: str, leaving: set[str]) -> Taste | None:
    return next(
        (
            each
            for each in saved.tastes
            if each.id not in leaving and each.text.casefold() == text.casefold()
        ),
        None,
    )


def _opposite(same: Taste, kind: Kind) -> UserError:
    return UserError(
        f"{same.id} already says the opposite ({same.kind}). Fix: pmag taste edit "
        f"{same.id} --kind {kind}, or add with --replaces {same.id}"
    )


def _move_to_removed(
    saved: Tastes,
    ids: Sequence[str],
    now: datetime,
    replaced_by: str | None = None,
    replacement_was_new: bool = False,
) -> None:
    saved.removed_notes += [
        RemovedNote(
            note=each,
            at=now,
            replaced_by=replaced_by,
            replacement_was_new=replacement_was_new,
        )
        for each in saved.tastes
        if each.id in ids
    ]
    saved.tastes = [each for each in saved.tastes if each.id not in ids]
    saved.removed |= dict.fromkeys(ids, now)


def _too_many_notes() -> UserError:
    return UserError(
        f"Taste keeps {MAX_TASTES} notes. Fix: remove old ones with pmag taste remove"
    )


def add_taste(
    kind: str,
    text: str,
    topic: str,
    source: str | None = None,
    replaces: Sequence[str] = (),
    *,
    video_types: Sequence[str] = (),
    is_compared: bool = True,
) -> Added:
    checked_kind = _one_kind(kind)
    checked_topic = _one_topic(topic)
    kept = checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    checked_source = _checked_source(source)
    given_types = checked_video_types(video_types)
    gone = list(dict.fromkeys(replaces))
    with _lock():
        saved = _saved()
        replaced = [_found(saved, id) for id in gone]
        same = _other_with_text(saved, kept, set(gone))
        if same and same.kind != checked_kind:
            raise _opposite(same, checked_kind)
        now = datetime.now().astimezone()
        if same and not gone:
            _set_video_types(same, given_types, now)
            saved.save(_path())
            return Added(same, [])
        if saved.tastes and not gone and not is_compared:
            raise NotCompared(saved.tastes)
        kept_types = given_types
        if gone and not given_types:
            kept_types = _all_video_types([*replaced, *([same] if same else [])])
        if same:
            _set_video_types(same, kept_types, now)
            made = same
        else:
            if len(saved.tastes) - len(gone) >= MAX_TASTES:
                raise _too_many_notes()
            number = _next_number(saved)
            made = Taste(
                id=f"t{number}",
                kind=checked_kind,
                text=kept,
                actor=actor(),
                at=now,
                topic=checked_topic,
                video_types=kept_types,
                source=checked_source,
            )
            saved.tastes.append(made)
            saved.next_number = number + 1
        saved.replaced |= dict.fromkeys(gone, made.id)
        _move_to_removed(saved, gone, now, made.id, made is not same)
        saved.save(_path())
    return Added(made, gone)


def merge_tastes(
    ids: Sequence[str],
    text: str | None = None,
    kind: str | None = None,
    video_types: Sequence[str] = (),
) -> Taste:
    merged_ids = list(dict.fromkeys(ids))
    if len(merged_ids) < 2:
        raise UserError("One note can't be merged. Fix: name two or more")
    checked_kind = None if kind is None else _one_kind(kind)
    given_types = checked_video_types(video_types)
    with _lock():
        saved = _saved()
        notes = [_found(saved, id) for id in merged_ids]
        newest = max(notes, key=_last_said)
        if len({each.kind for each in notes}) > 1 and None in (text, kind):
            raise UserError(
                "Those notes are of different kinds. Fix: give the one sentence with "
                "--text, and its --kind"
            )
        kept = (
            newest.text
            if text is None
            else checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
        )
        if same := _other_with_text(saved, kept, set(merged_ids)):
            raise UserError(f"{same.id} already says that. Fix: merge {same.id} too")
        now = datetime.now().astimezone()
        number = _next_number(saved)
        made = Taste(
            id=f"t{number}",
            kind=checked_kind or newest.kind,
            text=kept,
            actor=newest.actor if kept == newest.text else actor(),
            at=newest.at,
            said_at=_last_said(newest),
            changed_at=now,
            changed_by=actor(),
            topic=newest.topic,
            video_types=given_types or _all_video_types(notes),
            source=newest.source,
        )
        saved.next_number = number + 1
        saved.replaced |= dict.fromkeys(merged_ids, made.id)
        _move_to_removed(saved, merged_ids, now, made.id, True)
        saved.tastes.append(made)
        saved.save(_path())
    return made


def edit_taste(
    id: str,
    *,
    text: str | None = None,
    kind: str | None = None,
    topic: str | None = None,
    source: str | None = None,
    video_types: Sequence[str] | None = None,
) -> Taste:
    if all(each is None for each in (text, kind, topic, source, video_types)):
        raise UserError(
            "Nothing to change. Fix: give new text, --kind, --topic, --source, "
            "--video-type or --every-video"
        )
    checked_kind = None if kind is None else _one_kind(kind)
    checked_topic = None if topic is None else _one_topic(topic)
    checked_source = _checked_source(source)
    checked_types = None if video_types is None else checked_video_types(video_types)
    with _lock():
        saved = _saved()
        note = _found(saved, id)
        new_text = (
            note.text
            if text is None
            else checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
        )
        changes_text = new_text.casefold() != note.text.casefold()
        if changes_text and (same := _other_with_text(saved, new_text, {id})):
            raise UserError(
                f"{same.id} already says that. Fix: pmag taste remove {id}, "
                f"or pmag taste add --replaces {id} --replaces {same.id}"
            )
        now = datetime.now().astimezone()
        if changes_text or (checked_kind and checked_kind != note.kind):
            note.said_at = now
        elif not note.said_at:
            note.said_at = _last_said(note)
        note.text = new_text
        note.kind = checked_kind or note.kind
        note.topic = checked_topic or note.topic
        note.source = note.source if checked_source is None else checked_source
        if checked_types is not None:
            _set_video_types(note, checked_types, now)
        note.changed_at = now
        note.changed_by = actor()
        saved.save(_path())
    return note


def current_taste(id: str) -> str | None:
    saved = _saved()
    live = {each.id for each in saved.tastes}
    seen: set[str] = set()
    while id not in live:
        if id in seen or id not in saved.replaced:
            return None
        seen.add(id)
        id = saved.replaced[id]
    return id


def changed_since(when: datetime) -> list[str]:
    saved = _saved()
    return [
        *(each.id for each in saved.tastes if (each.changed_at or each.at) > when),
        *(id for id, at in saved.removed.items() if at > when),
    ]


def _video_types_row(each: Taste) -> dict[str, Any]:
    return {"video_types": each.video_types} if each.video_types else {}


def taste_row(each: Taste) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": each.id,
        "kind": each.kind,
        "topic": each.topic,
        "by": each.actor,
        "text": each.text,
        "source": each.source,
        "at": each.at.isoformat(),
    } | _video_types_row(each)
    if each.changed_at:
        row["changed_at"] = each.changed_at.isoformat()
        row["changed_by"] = each.changed_by
    return row


def _last_said(each: Taste) -> datetime:
    return each.said_at or each.changed_at or each.at


def _by_topic(notes: list[Taste]) -> list[Taste]:
    return sorted(notes, key=lambda each: TOPICS.index(each.topic))


def _matching_tastes(
    kinds: Sequence[str], topics: Sequence[str] | None = None
) -> list[Taste]:
    _checked_kinds(kinds)
    topics = topics or []
    _checked_topics(topics)
    return [
        each
        for each in _saved().tastes
        if (not kinds or each.kind in kinds) and (not topics or each.topic in topics)
    ]


def newest_tastes(
    kinds: Sequence[str], topics: Sequence[str] | None = None
) -> list[Taste]:
    return sorted(_matching_tastes(kinds, topics), key=_last_said, reverse=True)


def short_taste_row(each: Taste) -> dict[str, Any]:
    return {
        "id": each.id,
        "kind": each.kind,
        "topic": each.topic,
        "by": each.actor,
        "day": _last_said(each).date().isoformat(),
        "text": each.text,
    } | _video_types_row(each)


def topic_rows(notes: list[Taste]) -> list[dict[str, Any]]:
    return [taste_row(each) for each in _by_topic(notes)]


def taste_rows(kinds: Sequence[str]) -> list[dict[str, Any]]:
    return topic_rows(_matching_tastes(kinds))


def remove_tastes(ids: list[str]) -> list[str]:
    with _lock():
        saved = _saved()
        for id in ids:
            _found(saved, id)
        _move_to_removed(saved, ids, datetime.now().astimezone())
        saved.save(_path())
    return list(dict.fromkeys(ids))


def removed_tastes() -> list[RemovedNote]:
    return sorted(_saved().removed_notes, key=lambda each: each.at, reverse=True)


def removed_row(each: RemovedNote) -> dict[str, Any]:
    row = short_taste_row(each.note) | {"removed": each.at.date().isoformat()}
    return row | ({"replaced_by": each.replaced_by} if each.replaced_by else {})


def undo_taste(id: str) -> Undone:
    with _lock():
        saved = _saved()
        replacement = next((each for each in saved.tastes if each.id == id), None)
        back = _replaced_last(saved, id) if replacement else _removed_as(saved, id)
        if not back:
            raise _nothing_to_undo(id)
        now = datetime.now().astimezone()
        gone = id if replacement and back[0].replacement_was_new else None
        saved.removed_notes = [each for each in saved.removed_notes if each not in back]
        if gone:
            _move_to_removed(saved, [gone], now)
        for each in back:
            _refuse_the_same_words(saved, each.note)
            saved.tastes.append(_as_changed_now(each.note, now))
            saved.removed.pop(each.note.id, None)
            saved.replaced.pop(each.note.id, None)
        if len(saved.tastes) > MAX_TASTES:
            raise _too_many_notes()
        saved.save(_path())
    return Undone([each.note for each in back], gone)


def _removed_as(saved: Tastes, id: str) -> list[RemovedNote]:
    return [each for each in saved.removed_notes if each.note.id == id]


def _replaced_last(saved: Tastes, id: str) -> list[RemovedNote]:
    replaced = [each for each in saved.removed_notes if each.replaced_by == id]
    last = max((each.at for each in replaced), default=None)
    return [each for each in replaced if each.at == last]


def _nothing_to_undo(id: str) -> UserError:
    return UserError(
        f"{id} was not removed and replaced no note in the last {REMOVED_KEPT_DAYS} "
        "days. Fix: pmag taste removed"
    )


def _refuse_the_same_words(saved: Tastes, note: Taste) -> None:
    if same := _other_with_text(saved, note.text, set()):
        raise UserError(
            f"{same.id} already says what {note.id} said ({same.kind}). Fix: pmag "
            f"taste remove {same.id} first, or leave it"
        )


def _as_changed_now(note: Taste, now: datetime) -> Taste:
    note.said_at = _last_said(note)
    note.changed_at = now
    note.changed_by = actor()
    return note


def about_style() -> str:
    return _saved().about


def set_about(text: str) -> str:
    kept = checked_text(text, ABOUT_LENGTH, "The description of a style", minimum=1)
    with _lock():
        saved = _saved()
        saved.about = kept
        saved.save(_path())
    return kept


def guesses() -> list[Guess]:
    return _saved().unsure


def said_no_to() -> list[str]:
    return _saved().dropped


def _found_guess(saved: Tastes, id: str) -> Guess:
    for each in saved.unsure:
        if each.id == id:
            return each
    what = f"guess {id}" if re.fullmatch(r"u\d+", id) else "such guess"
    raise UserError(f"There is no {what}. Fix: pmag taste unsure list")


def _refuse_a_settled_guess(saved: Tastes, text: str) -> None:
    said = text.casefold()
    if said in saved.dropped:
        raise UserError("The user said no to that before. Fix: don't ask it again")
    if _other_with_text(saved, text, set()):
        raise UserError("That is a taste note already. Fix: pmag taste list")
    if any(each.text.casefold() == said for each in saved.unsure):
        raise UserError("That is asked already. Fix: pmag taste unsure list")


def add_guess(question: str, kind: str, topic: str, text: str) -> Guess:
    checked_question = checked_text(question, QUESTION_LENGTH, "A question", minimum=1)
    checked_kind, checked_topic = _one_kind(kind), _one_topic(topic)
    kept = checked_text(text, TASTE_LENGTH, "A taste note", minimum=1)
    with _lock():
        saved = _saved()
        _refuse_a_settled_guess(saved, kept)
        if len(saved.unsure) >= MAX_GUESSES:
            raise UserError(
                f"{MAX_GUESSES} guesses wait for an answer. Fix: wait, or remove one "
                "with pmag taste unsure remove"
            )
        made = Guess(
            id=f"u{saved.next_guess}",
            question=checked_question,
            kind=checked_kind,
            topic=checked_topic,
            text=kept,
        )
        saved.next_guess += 1
        saved.unsure.append(made)
        saved.save(_path())
    return made


def remove_guess(id: str) -> None:
    with _lock():
        saved = _saved()
        saved.unsure.remove(_found_guess(saved, id))
        saved.save(_path())


def answer_guess(id: str, yes: bool) -> str | None:
    guess = _found_guess(_saved(), id)
    note = None
    if yes:
        note = add_taste(guess.kind, guess.text, guess.topic, "answered question").made
    with _lock():
        saved = _saved()
        saved.unsure = [each for each in saved.unsure if each.id != id]
        if not yes:
            saved.dropped.append(guess.text.casefold())
        saved.save(_path())
    return note.id if note else None
