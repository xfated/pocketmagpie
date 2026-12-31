import re
import unicodedata
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from pocketmagpie.proxies import clips
from pocketmagpie.scan import File, library
from pocketmagpie.state import (
    OWNER_ACTORS,
    Brief,
    ColourChoice,
    Director,
    Folder,
    Follow,
    Note,
    Notes,
    UserError,
    actor,
    and_joined,
    clip_fix,
    locked,
    said_by,
)

NOTE_LENGTH = 1500
BRIEF_FIELD_LENGTH = 500
MOOD_LENGTH = 1000
PAGE_ACTOR = "you-ui"
PERMISSIONS_NOT_CHOICES = {"one_pass", "paths"}
MATERIAL = {"song", "inspo"}
STORY_LENGTH = 2000
GOAL_LENGTH = 1000
BRIEF_PEOPLE = 20
BRIEF_NAME_LENGTH = 80


def _notes(folder: Folder) -> Notes:
    path = folder.state / "notes.json"
    return Notes.load(path) if path.exists() else Notes()


def owner_notes(folder: Folder) -> dict[str, str]:
    found = _notes(folder).notes
    return {
        file.clip: found[file.id].text
        for file in clips(folder)
        if file.clip and file.id in found and found[file.id].actor in OWNER_ACTORS
    }


def saved_notes(folder: Folder) -> dict[str, Note]:
    return _notes(folder).notes


def clip_notes(folder: Folder, *, missing: bool) -> list[dict[str, Any]]:
    notes = _notes(folder).notes
    rows = [
        {
            "clip": file.clip,
            "length": round(file.video.duration, 2),
            "note": notes[file.id].text if file.id in notes else None,
            "by": said_by(notes[file.id].actor) if file.id in notes else None,
        }
        for file in clips(folder)
        if file.video
    ]
    return [row for row in rows if row["note"] is None or not missing]


# Saved text never says where a clip was filmed: refuse coordinates.
# Words or units between two numbers (1.2345 s to 2.5000 s) make them two measurements.
_DOT = r"[.,\u066b\uff0e\uff0c]"
_NUMBER = rf"[-+]?\d+{_DOT}\d{{3,}}"
_JOINER = r"(?:[\s,;:/|\\\-_\u2010\u2011\u2013\u2014\u2212\uff0c&]|(?i:and|north|south|east|west))"
_PLACES = {
    "a degree sign": r"[°º˚]",
    "a compass letter next to a number": r"\b[NSEW]\s?\d{1,3}(?:[.,]\d|\s+\d)|\d[.,]\d+\s?[NSEW]\b",
    "degrees, minutes and seconds": r"(?i)\d\s?d\s?\d+\s?m\s?\d+(?:[.,]\d+)?\s?s",
    "two long decimal numbers": rf"{_NUMBER}{_JOINER}{{1,4}}{_NUMBER}",
    "lat or lon before a long decimal number": (
        rf"(?i)\b(?:lat|lng|lon|latitude|longitude)\.?[\s:=]{{0,2}}{_NUMBER}"
    ),
}


def _range(minimum: int, limit: int) -> str:
    return f"at most {limit:,}" if minimum == 0 else f"{minimum} to {limit:,}"


def place_rule(text: str) -> str | None:
    return next((rule for rule, p in _PLACES.items() if re.search(p, text)), None)


ZERO_WIDTH_JOINER = "\u200d"
LINE_BREAKS = set("\r\n\u2028\u2029")


def is_invisible(char: str) -> bool:
    return unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp")


def _is_emoji_end(char: str) -> bool:
    return char == "\ufe0f" or unicodedata.category(char) in ("So", "Sk")


def _without_emoji_joiners(text: str) -> str:
    return "".join(
        char
        for before, char, after in zip(f" {text}", text, f"{text[1:]} ", strict=False)
        if not (
            char == ZERO_WIDTH_JOINER
            and _is_emoji_end(before)
            and unicodedata.category(after) == "So"
        )
    )


def checked_text(
    text: str, limit: int, noun: str, minimum: int = 0, *, lines: bool = False
) -> str:
    text = text.strip()
    if not minimum <= len(text) <= limit:
        raise UserError(f"{noun} has {_range(minimum, limit)} characters.")
    joined = text.replace(ZERO_WIDTH_JOINER, "")
    seen = (
        joined.translate(str.maketrans("", "", "\r\n\t"))
        if lines
        else _without_emoji_joiners(text)
    )
    if hidden := {char for char in seen if is_invisible(char)}:
        if hidden <= LINE_BREAKS and not lines:
            raise UserError(
                f"{noun} is one paragraph of visible text, without line breaks."
            )
        raise UserError(
            "Your words have a hidden character in them. "
            "Type them again instead of pasting."
        )
    if rule := place_rule(joined if lines else text):
        raise UserError(
            "Saved text never says where a clip was filmed, "
            f"and this has {rule}. Fix: describe what is seen instead"
        )
    return text


def clip_file(folder: Folder, clip: str) -> File:
    files = {f.clip: f for f in library(folder).files if f.clip}
    if clip not in files:
        # The text may be here by mistake, so a word that isn't a clip id isn't echoed.
        what = clip if re.fullmatch(r"c\d+", clip) else "That"
        raise UserError(f"{what} isn't a clip. Fix: {clip_fix(files)}")
    return files[clip]


def _refuse_over_the_owners_note(clip: str, old: Note | None, asked: bool) -> None:
    if old and old.actor in OWNER_ACTORS and actor() == "claude" and not asked:
        raise UserError(
            f"The user wrote the note on {clip}. Fix: leave it, or add --asked only "
            "if the user asked for the change in words"
        )


def set_note(folder: Folder, clip: str, text: str, asked: bool = False) -> Note:
    file = clip_file(folder, clip)
    text = checked_text(text, NOTE_LENGTH, "A note", minimum=1)
    made = Note(text=text, actor=actor(), at=datetime.now().astimezone())
    with locked(folder.state / "stamps/notes.lock"):
        notes = _notes(folder)
        old = notes.notes.get(file.id)
        _refuse_over_the_owners_note(clip, old, asked)
        if old and made.actor in OWNER_ACTORS:
            by_owner = old.actor in OWNER_ACTORS
            made.instead_of = old.instead_of if by_owner else old.text
        notes.notes[file.id] = made
        notes.save(folder.state / "notes.json")
    return made


def remove_note(folder: Folder, clip: str, asked: bool = False) -> bool:
    file = clip_file(folder, clip)
    with locked(folder.state / "stamps/notes.lock"):
        notes = _notes(folder)
        old = notes.notes.pop(file.id, None)
        _refuse_over_the_owners_note(clip, old, asked)
        if old and old.instead_of:
            notes.notes[file.id] = Note(
                text=old.instead_of, actor="claude", at=datetime.now().astimezone()
            )
        if old:
            notes.save(folder.state / "notes.json")
    return old is not None


def brief(folder: Folder) -> Brief:
    path = folder.artifacts / "brief.json"
    return Brief.load(path) if path.exists() else Brief()


def _names(people: list[str]) -> list[str]:
    names = [checked_text(name, BRIEF_NAME_LENGTH, "A name") for name in people]
    return list(dict.fromkeys(name for name in names if name))


def _head_of_the_cut(folder: Folder) -> Path:
    return folder.artifacts / "edits/head.json"


def has_a_cut(folder: Folder) -> bool:
    return _head_of_the_cut(folder).exists()


def cut_changed_at(folder: Folder) -> datetime | None:
    if not has_a_cut(folder):
        return None
    changed = _head_of_the_cut(folder).stat().st_mtime
    return datetime.fromtimestamp(changed).astimezone()


def has_a_plan_or_cut(folder: Folder) -> bool:
    return has_a_cut(folder) or any((folder.artifacts / "plans").glob("plan-*.md"))


def work_has_begun(folder: Folder, saved: Brief) -> bool:
    return saved.one_pass or has_a_plan_or_cut(folder)


def shown_light(folder: Folder, saved: Brief) -> bool:
    if saved.guiding_light is None:
        return not has_a_cut(folder)
    return saved.guiding_light


def waiting_fields(folder: Folder) -> list[str]:
    try:
        return list(brief(folder).waiting)
    except UserError:
        return []


BriefValue = str | int | list[str]


def _checked_brief_value(field: str, value: BriefValue) -> Any:
    if isinstance(value, int | Follow | Director | ColourChoice):
        return value
    if isinstance(value, list):
        if len(value) > BRIEF_PEOPLE:
            raise UserError(f"A brief has at most {BRIEF_PEOPLE} people.")
        return _names(value)
    longest = {"story": STORY_LENGTH, "goal": GOAL_LENGTH, "mood": MOOD_LENGTH}.get(
        field, BRIEF_FIELD_LENGTH
    )
    noun = f"The {field.replace('_', ' ')}"
    return checked_text(value, longest, noun, lines=field == "mood")


def _refuse_over_the_page(saved: Brief, changes: dict[str, Any]) -> None:
    taken = [
        field.replace("_", " ")
        for field, value in changes.items()
        if field in saved.from_page and value != getattr(saved, field)
    ]
    if taken:
        raise UserError(
            f"The user chose the {and_joined(taken)} on the page. Fix: leave it, or "
            "add --asked only if the user asked for the change in words"
        )


def _with_change(
    waiting: dict[str, str | bool | None], field: str, before: Any, after: Any
) -> dict[str, str | bool | None]:
    made = dict(waiting)
    if field not in made:
        if before != after:
            made[field] = before
    elif made[field] == after:
        del made[field]
    return made


def _waiting_after(
    folder: Folder, saved: Brief, changes: dict[str, Any]
) -> dict[str, str | bool | None]:
    waiting = saved.waiting
    for field, value in changes.items():
        before = (
            shown_light(folder, saved)
            if field == "guiding_light"
            else getattr(saved, field)
        )
        waiting = _with_change(waiting, field, before, value)
    return waiting


def _page_marks(
    folder: Folder, saved: Brief, changes: dict[str, Any], who: str, asked: bool
) -> dict[str, Any]:
    chosen = {
        field: value
        for field, value in changes.items()
        if field not in PERMISSIONS_NOT_CHOICES
    }
    if asked:
        return {
            "from_page": [each for each in saved.from_page if each not in chosen],
            "waiting": {
                field: before
                for field, before in saved.waiting.items()
                if field not in chosen
            },
        }
    if who != PAGE_ACTOR:
        return {}
    begun = work_has_begun(folder, saved)
    return {
        "from_page": list(dict.fromkeys([*saved.from_page, *chosen])),
        "waiting": _waiting_after(folder, saved, chosen) if begun else saved.waiting,
    }


def _story_question_marks(
    folder: Folder, saved: Brief, story: str, who: str
) -> dict[str, Any]:
    chosen = [field for field in saved.from_page if field != "story"]
    if story and who == PAGE_ACTOR:
        chosen.append("story")
    first = not saved.story and "story" not in saved.waiting and not has_a_cut(folder)
    waiting = saved.waiting
    if work_has_begun(folder, saved) and not first:
        waiting = _waiting_after(folder, saved, {"story": story})
    return {"from_page": chosen, "waiting": waiting}


def _stamp() -> dict[str, Any]:
    return {"actor": actor(), "at": datetime.now().astimezone()}


def set_brief(
    folder: Folder,
    changes: dict[str, BriefValue],
    asked: bool = False,
    *,
    by_story_question: bool = False,
) -> Brief:
    if not changes:
        raise UserError(
            "Say what to change, such as --mood. Fix: pmag brief set --help"
        )
    return change_brief(
        folder, lambda _: changes, asked, by_story_question=by_story_question
    )


def change_brief(
    folder: Folder,
    changes_to: Callable[[Brief], dict[str, BriefValue]],
    asked: bool = False,
    *,
    by_story_question: bool = False,
) -> Brief:
    with locked(folder.state / "stamps/brief.lock"):
        saved = brief(folder)
        checked = {
            field: _checked_brief_value(field, value)
            for field, value in changes_to(saved).items()
        }
        if not checked:
            return saved
        who = actor()
        another_director = checked.get("director", saved.director) != saved.director
        if another_director and who != PAGE_ACTOR:
            checked.setdefault("story", "")
        if who == "claude" and not (asked or by_story_question):
            _refuse_over_the_page(saved, checked)
        marks = (
            _story_question_marks(folder, saved, str(checked["story"]), who)
            if by_story_question
            else _page_marks(folder, saved, checked, who, asked)
        )
        if checked.get("reference", saved.reference) != saved.reference:
            checked.setdefault("follow", None)
        made = saved.model_copy(update=checked | marks | _stamp())
        made.save(folder.artifacts / "brief.json")
    return made


def _reference_switch(saved: Brief, field: str, added: str | None) -> dict[str, Any]:
    if field != "inspo" or not saved.reference or saved.reference == added:
        return {}
    return {"reference": added, "follow": None}


def mark_changed_on_page(
    folder: Folder, field: str, before: str | None, after: str | None
) -> None:
    with locked(folder.state / "stamps/brief.lock"):
        saved = brief(folder)
        changes = _reference_switch(saved, field, after)
        if work_has_begun(folder, saved):
            waiting = _with_change(saved.waiting, field, before, after)
            if waiting != saved.waiting:
                changes["waiting"] = waiting
        if changes:
            made = saved.model_copy(update=changes | _stamp())
            made.save(folder.artifacts / "brief.json")


def _time_given(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def finish_waiting(folder: Folder, fields: list[str], read_at: str) -> Brief:
    done = {field.replace("-", "_") for field in fields}
    if not done <= Brief.model_fields.keys() | MATERIAL:
        raise UserError(
            "That isn't a field of the brief. Fix: name the fields in waiting, from "
            "pmag brief --json"
        )
    with locked(folder.state / "stamps/brief.lock"):
        saved = brief(folder)
        if saved.at is None or _time_given(read_at) != saved.at:
            raise UserError(
                "The brief changed since you read it. Fix: read pmag brief --json again"
            )
        waiting = {
            field: before
            for field, before in saved.waiting.items()
            if field not in done
        }
        made = saved.model_copy(update={"waiting": waiting})
        made.save(folder.artifacts / "brief.json")
    return made


def require_agreed_story(folder: Folder) -> None:
    saved = brief(folder)
    if saved.director is Director.movie and not saved.story:
        raise UserError(
            "A short film or music video is planned and built only once its story is "
            "agreed. Fix: offer stories with pmag ask (the movie skill's story.md)"
        )
