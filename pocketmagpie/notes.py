import re
import unicodedata
from datetime import datetime
from typing import Any

from pocketmagpie.proxies import clips
from pocketmagpie.scan import library
from pocketmagpie.state import Folder, Note, Notes, UserError, actor, locked

NOTE_LENGTH = 1500


def _notes(folder: Folder) -> Notes:
    path = folder.state / "notes.json"
    return Notes.load(path) if path.exists() else Notes()


def clip_notes(folder: Folder, *, missing: bool) -> list[dict[str, Any]]:
    notes = _notes(folder).notes
    rows = [
        {
            "clip": file.clip,
            "length": round(file.video.duration, 2),
            "note": notes[file.id].text if file.id in notes else None,
        }
        for file in clips(folder)
        if file.video
    ]
    return [row for row in rows if row["note"] is None or not missing]


# Notes never say where a clip was filmed: refuse anything that looks like coordinates.
# Words or units between two numbers (1.2345 s to 2.5000 s) make them two measurements.
_DOT = r"[.,\u066b\uff0e\uff0c]"
_NUMBER = rf"[-+]?\d+{_DOT}\d{{3,}}"
_JOINER = r"(?:[\s,;:/|\\\-_\u2010\u2011\u2013\u2014\u2212\uff0c&]|(?i:and|north|south|east|west))"
_PLACES = {
    "a degree sign": r"[°º˚]",
    "a compass letter next to a number": r"\b[NSEW]\s?\d|\d\s?[NSEW]\b",
    "degrees, minutes and seconds": r"(?i)\d\s?d\s?\d+\s?m\s?\d+(?:[.,]\d+)?\s?s",
    "two long decimal numbers": rf"{_NUMBER}{_JOINER}{{1,4}}{_NUMBER}",
    "lat or lon before a long decimal number": (
        rf"(?i)\b(?:lat|lng|long?|latitude|longitude)\.?[\s:=]{{0,2}}{_NUMBER}"
    ),
}


def set_note(folder: Folder, clip: str, text: str) -> Note:
    text = text.strip()
    files = {f.clip: f for f in library(folder).files if f.clip}
    if clip not in files:
        # The text may be here by mistake, so a word that isn't a clip id isn't echoed.
        what = clip if re.fullmatch(r"c\d+", clip) else "That"
        raise UserError(f"{what} isn't a clip. Fix: pick one of {', '.join(files)}")
    if not 0 < len(text) <= NOTE_LENGTH:
        raise UserError(f"A note has 1 to {NOTE_LENGTH:,} characters.")
    if any(unicodedata.category(char) in ("Cc", "Cf", "Zl", "Zp") for char in text):
        raise UserError("A note is one paragraph of visible text, without line breaks.")
    for rule, pattern in _PLACES.items():
        if re.search(pattern, text):
            raise UserError(
                f"Notes never say where a clip was filmed, and this has {rule}. "
                "Fix: describe what is seen instead"
            )
    made = Note(text=text, actor=actor(), at=datetime.now().astimezone())
    with locked(folder.state / "stamps/notes.lock"):
        notes = _notes(folder)
        notes.notes[files[clip].id] = made
        notes.save(folder.state / "notes.json")
    return made
