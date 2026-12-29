import re
import unicodedata
from datetime import datetime
from typing import Any

from pocketmagpie.proxies import clips
from pocketmagpie.scan import File, library
from pocketmagpie.state import (
    OWNER_ACTORS,
    Brief,
    Director,
    Folder,
    Follow,
    Note,
    Notes,
    UserError,
    actor,
    clip_fix,
    locked,
    said_by,
)

NOTE_LENGTH = 1500
BRIEF_FIELD_LENGTH = 500
STORY_LENGTH = 2000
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
    if any(is_invisible(char) for char in seen):
        kind = "visible text" if lines else "one paragraph of visible text"
        ending = "." if lines else ", without line breaks."
        raise UserError(f"{noun} is {kind}{ending}")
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


def set_brief(folder: Folder, changes: dict[str, str | int | list[str]]) -> Brief:
    if not changes:
        raise UserError(
            "Say what to change, such as --mood. Fix: pmag brief set --help"
        )
    checked: dict[str, Any] = {}
    for field, value in changes.items():
        if isinstance(value, int | Follow | Director):
            checked[field] = value
        elif isinstance(value, list):
            if len(value) > BRIEF_PEOPLE:
                raise UserError(f"A brief has at most {BRIEF_PEOPLE} people.")
            checked[field] = _names(value)
        else:
            longest = STORY_LENGTH if field == "story" else BRIEF_FIELD_LENGTH
            checked[field] = checked_text(
                value, longest, f"The {field.replace('_', ' ')}"
            )
    stamp = {"actor": actor(), "at": datetime.now().astimezone()}
    with locked(folder.state / "stamps/brief.lock"):
        saved = brief(folder)
        if checked.get("reference", saved.reference) != saved.reference:
            checked.setdefault("follow", None)
        if checked.get("director", saved.director) != saved.director:
            checked.setdefault("story", "")
        made = saved.model_copy(update=checked | stamp)
        made.save(folder.artifacts / "brief.json")
    return made


def require_agreed_story(folder: Folder) -> None:
    saved = brief(folder)
    if saved.director is Director.movie and not saved.story:
        raise UserError(
            "A short film or music video is planned and built only once its story is "
            "agreed. Fix: propose stories (the movie skill's story.md), and after the "
            "owner's yes, pmag brief set --story"
        )
