"""Grouping files into outings. Only `outings.json` changes, never the files."""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from datetime import date as Date
from itertools import chain, count
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import (
    BeforeValidator,
    Field,
    ValidationError,
    model_validator,
)

from pocketmagpie.scan import File, library
from pocketmagpie.state import (
    NAME_PATTERN,
    Folder,
    Note,
    Notes,
    State,
    Step,
    UserError,
    actor,
    fingerprint,
    folder_settings,
    locked,
    merge_settings,
    names_lock,
    note_change,
)

GAP_HOURS = 3
MAX_GAP_HOURS = 24 * 365

# Also a folder name, so it must not lead anywhere else.
Slug = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]


class Entry(State):
    id: str
    path: str


class Outing(State):
    id: Slug
    label: str
    date: Date
    files: list[Entry]


class Outings(State):
    """`outings.json`, which people may edit by hand."""

    gap_hours: float = Field(default=GAP_HOURS, gt=0, le=MAX_GAP_HOURS)
    outings: list[Outing]
    ungrouped: list[Entry]

    @model_validator(mode="after")
    def _everything_once(self) -> Self:
        ids = [outing.id for outing in self.outings]
        ids += [entry.id for entry in self.entries()]
        for name, times in Counter(ids).items():
            if times > 1:
                raise ValueError(f"{name} is listed twice")
        return self

    def entries(self) -> list[Entry]:
        grouped = [entry for outing in self.outings for entry in outing.files]
        return grouped + self.ungrouped

    def find(self, name: str) -> Outing:
        """The outing with this id, or the only one that starts with it."""
        if not self.outings:
            raise UserError("There are no outings. Fix: add clips that have a date")
        found = [outing for outing in self.outings if outing.id.startswith(name)]
        exact = [outing for outing in found if outing.id == name]
        if len(exact or found) != 1:
            ids = ", ".join(outing.id for outing in found or self.outings)
            raise UserError(f"No single outing matches that name. Choose from: {ids}")
        return (exact or found)[0]


class SongSettings(State):
    start: float = Field(default=0.0, ge=0)  # Where in the song the reel starts.
    fade_out: float = Field(default=1.5, ge=0)  # Seconds.
    # Beats to move every bar, if the bars start wrong.
    downbeat_offset: int = Field(default=0, ge=-16, le=16)


# More beats than this can be longer than a bar, and every bar starts with a cut.
Pace = Annotated[str, Field(pattern="^(1 beat|[23] beats|1 bar|[2-8] bars)$")]


class Pacing(State):
    """How often the picture changes in quiet, medium and loud bars."""

    low: Pace = "2 bars"
    mid: Pace = "1 bar"
    high: Pace = "2 beats"
    # A shot that would be longer is cut again, because bars are long in a slow song.
    max_seconds: float = Field(default=5, ge=1)


class Look(State):
    """A creative look, and how much of it to mix in."""

    preset: Annotated[str, Field(pattern=NAME_PATTERN)] | None = "muted_film"
    strength: float = Field(default=0.6, ge=0, le=1)


class Framing(State):
    """How a clip fills a format of another shape: cropped, or whole with bars."""

    default_mode: Literal["fill", "fit"] = "fill"


Weight = Annotated[float, Field(ge=0, le=1)]


class Weights(State):
    """How much each reason counts when the app chooses the shots."""

    quality: Weight = 0.6
    energy: Weight = 0.4  # Calm shots in quiet parts, lively ones in loud parts.
    variety: Weight = 0.3  # Against showing one clip again.
    rating: Weight = 0.3  # Your stars.


# A shot, and where it goes. Without a place, the app chooses a strong moment.
Hero = Annotated[str, Field(pattern="^[^@ ]+(@(low|mid|high|end))?$")]
Stars = Annotated[int, Field(ge=1, le=5)]


def _without_cleared(ratings: Any) -> Any:
    ratings = {} if ratings is None else ratings
    if not isinstance(ratings, dict):
        return ratings
    return {shot: stars for shot, stars in ratings.items() if stars is not None}


class OutingSettings(State):
    """`outing.json`"""

    vibe: str | None = None  # The last one that filled in the settings below.
    song: SongSettings = SongSettings()
    length: float = Field(default=30.0, ge=1)  # Seconds, or less if the song ends.
    pacing: Pacing = Pacing()
    # Where slow-motion files are slowed.
    slowmo_in: list[Literal["low", "mid", "high"]] = Field(default=["low", "mid"])
    weights: Weights = Weights()
    hero_shots: list[Hero] = Field(default_factory=list)
    must_include: list[str] = Field(default_factory=list)
    exclude: list[str] = Field(default_factory=list)
    ratings: Annotated[dict[str, Stars], BeforeValidator(_without_cleared)] = Field(
        default_factory=dict
    )
    # Shots with fewer stars aren't used. Shots without stars are.
    min_rating: Stars = 1
    look: Look = Look()
    formats: list[str] | None = Field(default=None, min_length=1)  # Or the preset's.
    framing: Framing = Framing()
    # How far each shot goes towards the light and white balance of the outing.
    colour_match: float = Field(default=0.5, ge=0, le=1)


def outing_folder(folder: Folder, outing: Outing) -> Path:
    return folder.state / "outings" / outing.id


def outing_settings(folder: Folder, outing: Outing) -> OutingSettings:
    path = outing_folder(folder, outing) / "outing.json"
    return OutingSettings.load(path) if path.exists() else OutingSettings()


def parse_settings(values: dict[str, Any]) -> OutingSettings:
    try:
        return OutingSettings.model_validate(values)
    except ValidationError as error:
        first = error.errors()[0]
        name = ".".join(map(str, first["loc"]))
        raise UserError(
            f"The setting {name} is wrong: {first['msg']}. Fix: see pmag set "
            "<outing>, or the vibes in config.json"
        ) from None


def change_settings(
    folder: Folder, outing: Outing, changes: dict[str, Any], save: bool = True
) -> OutingSettings:
    """Change these settings, such as `{"song": {"start": 5}}`, and keep the others."""
    place = outing_folder(folder, outing)
    with locked(place / "stamps/edit.lock"):
        old = outing_settings(folder, outing)
        new = parse_settings(merge_settings(old.model_dump(), changes))
        if not save:
            return new
        new.save(place / "outing.json")
        for name in OutingSettings.model_fields:
            if getattr(new, name) != getattr(old, name):
                note_change(place / f"settings.{name}")
        return new


def load_outings(folder: Folder) -> Outings:
    path = folder.state / "outings.json"
    if not path.exists():
        raise UserError("There are no outings yet. Fix: pmag outings")
    return Outings.load(path)


def outings_step(folder: Folder) -> Step:
    def inputs() -> dict[str, str]:
        return {"files": fingerprint([[f.id, f.path] for f in _files(folder).values()])}

    return Step("outings", folder.state / "stamps", inputs)


def update_outings(
    folder: Folder, gap_hours: float | None = None, save: bool = True
) -> Outings:
    """Group the files. If they are grouped already, only add new and moved files."""
    with locked(outings_step(folder).lock):
        exists = (folder.state / "outings.json").exists()
        outings = load_outings(folder) if exists else None
        if not outings or not outings.entries():
            hours = GAP_HOURS if gap_hours is None else gap_hours
            return _save(folder, _propose(folder, hours, names=[]), save)
        if gap_hours is not None:
            raise UserError("The files are grouped already. Fix: add --regroup")
        _add_new_files(folder, outings)
        return _save(folder, outings, save)


def _add_new_files(folder: Folder, outings: Outings) -> None:
    files, times = _files(folder), capture_times(folder)
    for entry in outings.entries():
        if entry.id in files:
            entry.path = files[entry.id].path
    known = {entry.id for entry in outings.entries()}
    gap = timedelta(hours=outings.gap_hours)
    new = [f for f in sorted(files.values(), key=_by_time(times)) if f.id not in known]
    # Backwards too: a file before an outing may be near it only through a later one.
    for file in new + new[::-1]:
        if file.id in known:
            continue
        near = [
            (abs(times[file.id] - times[entry.id]), number)
            for number, outing in enumerate(outings.outings)
            for entry in outing.files
            if file.id in times and entry.id in times
        ]
        distance, number = min(near, default=(gap, None))
        if number is not None and distance <= gap:
            joined = outings.outings[number].files
            joined.append(Entry(id=file.id, path=file.path))
            joined.sort(key=_by_time(times))
            known.add(file.id)
    outings.ungrouped += [
        Entry(id=file.id, path=file.path) for file in new if file.id not in known
    ]


def regroup(folder: Folder, gap_hours: float | None, save: bool) -> Outings:
    """Group from the start. An outing that starts with the same file keeps its name."""
    with locked(outings_step(folder).lock):
        current = load_outings(folder)
        hours = current.gap_hours if gap_hours is None else gap_hours
        return _save(folder, _propose(folder, hours, current.outings), save)


def rename(folder: Folder, name: str, label: str, save: bool = True) -> Outings:
    with locked(outings_step(folder).lock):
        outings = load_outings(folder)
        outing = outings.find(name)
        old = outing_folder(folder, outing)
        used = _used_ids(folder, outings.outings) - {outing.id}
        outing.id = _free_id(_slug(label), used)
        outing.label = label
        if not save or outing.id == old.name:
            return _save(folder, outings, save)
        # Nothing may work in the folder while it gets its new name, or start to.
        with (
            locked(old / "stamps/edit.lock"),
            locked(old / "stamps/video.lock"),
            locked(names_lock(folder.state)),
        ):
            old.rename(outing_folder(folder, outing))
            found = _save(folder, outings, save)
        note_change(old)  # `why` follows the old name.
        note_change(outing_folder(folder, outing))
        return found


def merge(folder: Folder, name: str, others: list[str], save: bool = True) -> Outings:
    with locked(outings_step(folder).lock):
        outings = load_outings(folder)
        outing = outings.find(name)
        for other in [outings.find(other) for other in others]:
            if other is outing or other not in outings.outings:
                raise UserError(
                    f"{other.id} is named twice. Fix: name each outing once."
                )
            outing.files += other.files
            outings.outings.remove(other)
        _tidy(outing, capture_times(folder))
        return _save(folder, outings, save)


def split(folder: Folder, name: str, first: str, save: bool = True) -> Outings:
    """Move this file and the later ones to a new outing."""
    with locked(outings_step(folder).lock):
        outings = load_outings(folder)
        outing = outings.find(name)
        place = outing.files.index(_find_entry(folder, outing.files, first))
        if place == 0:
            raise UserError(
                f"{first} is the first file of {outing.id}. Choose a later one."
            )
        new = Outing(id="new", label="", date=outing.date, files=outing.files[place:])
        _tidy(new, capture_times(folder))
        new.id = _free_id(str(new.date), _used_ids(folder, outings.outings))
        del outing.files[place:]
        outings.outings.append(new)
        return _save(folder, outings, save)


def move(folder: Folder, file: str, target: str, save: bool = True) -> Outings:
    with locked(outings_step(folder).lock):
        outings = load_outings(folder)
        to = None if target == "ungrouped" else outings.find(target)
        entry = _find_entry(folder, outings.entries(), file)
        if entry in outings.ungrouped:
            outings.ungrouped.remove(entry)
        for outing in list(outings.outings):
            if entry in outing.files:
                outing.files.remove(entry)
                if not outing.files and outing is not to:
                    outings.outings.remove(outing)
        if to:
            to.files.append(entry)
            _tidy(to, capture_times(folder))
        else:
            outings.ungrouped.append(entry)
        return _save(folder, outings, save)


def _propose(folder: Folder, gap_hours: float, names: list[Outing]) -> Outings:
    """Start a new outing after each gap in the capture times."""
    if not 0 < gap_hours <= MAX_GAP_HOURS:
        raise UserError(
            f"The gap must be more than 0 and at most {MAX_GAP_HOURS} hours."
        )
    files, times = _files(folder), capture_times(folder)
    old = {outing.files[0].id: outing for outing in names if outing.files}
    used = _used_ids(folder, names)
    outings: list[Outing] = []
    ungrouped = []
    last = None
    for file in sorted(files.values(), key=_by_time(times)):
        entry = Entry(id=file.id, path=file.path)
        if file.id not in times:
            ungrouped.append(entry)
            continue
        taken = times[file.id]
        if last is None or taken - last > timedelta(hours=gap_hours):
            same = old.get(file.id)
            new_id = same.id if same else _free_id(str(taken.date()), used)
            used.add(new_id)
            label = same.label if same else ""
            outings.append(Outing(id=new_id, label=label, date=taken.date(), files=[]))
        outings[-1].files.append(entry)
        last = taken
    return Outings(gap_hours=gap_hours, outings=outings, ungrouped=ungrouped)


def _save(folder: Folder, outings: Outings, save: bool) -> Outings:
    """Check the outings, and save them in the order they were shot."""
    by_time = _by_time(capture_times(folder))
    valid = Outings(
        gap_hours=outings.gap_hours,
        outings=sorted(
            outings.outings,
            key=lambda o: (o.date, [by_time(file) for file in o.files]),
        ),
        ungrouped=outings.ungrouped,
    )

    def work() -> tuple[Outings, list[Path]]:
        path = folder.state / "outings.json"
        before = load_outings(folder).outings if path.exists() else []
        valid.save(path)
        for outing in valid.outings:
            if outing.files not in [old.files for old in before]:
                note_change(outing_folder(folder, outing) / "files")
        return valid, [path]

    return outings_step(folder).run(work) if save else valid


def _tidy(outing: Outing, times: dict[str, datetime]) -> None:
    """Put the files in time order, and take the date from the first one."""
    outing.files.sort(key=_by_time(times))
    if outing.files and outing.files[0].id in times:
        outing.date = times[outing.files[0].id].date()


def _by_time(
    times: dict[str, datetime],
) -> Callable[[File | Entry], tuple[datetime, str]]:
    """Sorts files by capture time. Files without one come last, by path."""
    last = datetime.max.replace(tzinfo=UTC)
    return lambda file: (times.get(file.id, last), file.path)


def _files(folder: Folder) -> dict[str, File]:
    files = library(folder).files
    return {
        file.id: file for file in files if file.kind != "audio" and not file.missing
    }


def capture_times(folder: Folder) -> dict[str, datetime]:
    """Capture times, corrected for camera clocks that are set wrong."""
    offsets = folder_settings(folder).clock_offsets
    return {
        file.id: file.taken + timedelta(hours=offsets.get(file.camera or "", 0))
        for file in library(folder).files
        if file.taken
    }


def _find_entry(folder: Folder, entries: list[Entry], name: str) -> Entry:
    """The file with this clip id, such as c014, this path or this file id."""
    ids = {file.id for file in library(folder).files if name in (file.clip, file.path)}
    for entry in entries:
        if entry.id == name or entry.id in ids:
            return entry
    raise UserError(f"{name} is not there. Fix: use a clip id such as c014, or a path.")


def _used_ids(folder: Folder, outings: list[Outing]) -> set[str]:
    """Ids in use, ids of old outings whose edits are still saved, and "ungrouped"."""
    saved = (folder.state / "outings").glob("*")
    return {"ungrouped", *(o.id for o in outings), *(path.name for path in saved)}


def _free_id(wanted: str, used: set[str]) -> str:
    numbered = (f"{wanted}-{number}" for number in count(2))
    return next(name for name in chain([wanted], numbered) if name not in used)


def _slug(label: str) -> str:
    plain = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-") or "outing"


NOTE_LENGTH = 1500


def _notes(folder: Folder) -> Notes:
    path = folder.state / "notes.json"
    return Notes.load(path) if path.exists() else Notes()


def clip_notes(
    folder: Folder, outing: Outing | None = None, *, missing: bool
) -> list[dict[str, Any]]:
    """The clips of an outing, or of all outings, each with its length and note."""
    outings = [outing] if outing else load_outings(folder).outings
    ids = {entry.id for each in outings for entry in each.files}
    notes = _notes(folder).notes
    rows = [
        {
            "clip": file.clip,
            "length": round(file.video.duration, 2),
            "note": notes[file.id].text if file.id in notes else None,
        }
        for file in library(folder).files
        if file.id in ids and file.video and not file.missing
    ]
    return [row for row in rows if row["note"] is None or not missing]


# Notes never say where a clip was filmed. Two long decimal numbers (3 or more decimals)
# with up to 4 separators between them, such as `41.40338, 2.17403` or `-33.9 and
# 151.2093`, are refused. So are a degree sign and a compass letter next to a number.
# Words or units between the numbers (`1.2345 s to 2.5000 s`) make them two measurements.
_NUMBERS = r"[-+]?\d+[.,]\d{3,}(?:[\s,;:/|\\\-_\u2010\u2011\u2013\u2014\u2212\uff0c&]|and){1,4}[-+]?\d+[.,]\d{3,}"
_PLACES = {
    "a degree sign": r"[°º˚]",
    "a compass letter next to a number": r"\b[NSEW]\s?\d|\d\s?[NSEW]\b",
    "two long decimal numbers": _NUMBERS,
    "lat or lon before a long decimal number": (
        r"(?i)\b(?:lat|lng|long?|latitude|longitude)\b\.?[\s:=]{0,2}[-+]?\d+[.,]\d{3,}"
    ),
}


def set_note(folder: Folder, clip: str, text: str) -> Note:
    """Keep what was seen in a clip, in place of an older note."""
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
