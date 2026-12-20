import os
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

from pydantic import AwareDatetime

from pocketmagpie.describe import Described, described
from pocketmagpie.library import (
    MOST_NAME_LENGTH,
    Library,
    name_rule,
    plain_record,
    record_file,
    write_with_record,
)
from pocketmagpie.song import (
    BeatTimes,
    load_source,
    place_song,
    refuse_claude_outside,
    song_facts,
    to_flac,
)
from pocketmagpie.sound.labels import heard_labels
from pocketmagpie.state import (
    AUDIO,
    VIDEO,
    Folder,
    Seconds,
    UserError,
    file_hash,
    locked,
    refuse_claude,
    refuse_devices,
    tilde,
)
from pocketmagpie.tools import run_tool

SONG_NAME = name_rule("a-z0-9_")
SONG_SOURCES = AUDIO | VIDEO
MOST_SOURCE_BYTES = 16 * 2**30
FALLBACK_NAME = "song"


class KeptSong(Described):
    source: str
    added: AwareDatetime
    sound_hash: str
    length: Seconds
    tempo: float | None = None
    beats: list[Seconds]
    downbeats: list[Seconds]
    bands: str
    licence: str | None = None
    credit: str | None = None
    cleared: bool | None = None


class Kept(NamedTuple):
    name: str
    path: Path
    new: bool


def read_kept(path: Path) -> KeptSong:
    if path.is_symlink():
        raise UserError(f"{path.name} is a link. Fix: remove the link")
    refuse_devices(path)
    # Only a plain record is read, so a link can't show another file's text.
    if record := plain_record(path):
        try:
            return KeptSong.load(record)
        except UserError:
            pass
    raise UserError(
        f"{path.stem} has no record that can be read. Fix: move {path.name} out of "
        "~/.pocketmagpie/songs and take the song again"
    )


songs = Library(
    kind="song",
    folder_name="songs",
    suffixes=SONG_SOURCES,
    most_bytes=MOST_SOURCE_BYTES,
    name_rule=SONG_NAME,
    name_help="letters, digits or _",
    read_facts=read_kept,
    stored_suffix=".flac",
)


class PlacedSong(NamedTuple):
    name: str
    record: KeptSong


def refuse_linked_library() -> None:
    # A linked songs folder would let a kept song, or its record, be read from or
    # written to wherever the link leads.
    if songs.folder.is_symlink():
        raise UserError(f"{tilde(songs.folder)} is a link. Fix: remove the link")


def hash_sound(flac: Path) -> str:
    printed = run_tool(
        "ffmpeg", "-i", flac, "-map", "0:a:0", "-f", "hash", "-hash", "sha256"
    )
    found = re.search(rb"SHA256=([0-9a-f]{64})", printed)
    if not found:
        raise UserError(f"{flac.name} can't be read as sound")
    return f"sha256:{found[1].decode()}"


def _taken(name: str) -> bool:
    return songs.path(name) is not None or (songs.folder / f"{name}.json").exists()


def refuse_taken(name: str) -> None:
    if _taken(name):
        raise UserError(f"The name {name} is already used. Fix: choose another --name")


def free_name(wanted: str | None, source: Path) -> str:
    if wanted is not None:
        refuse_taken(wanted)
        return wanted
    base = songs.default_name(source)
    if not re.search("[a-z0-9]", base):
        base = FALLBACK_NAME
    name, number = base, 1
    while _taken(name):
        number += 1
        ending = f"_{number}"
        name = base[: MOST_NAME_LENGTH - len(ending)] + ending
    return name


def find_kept(sound_hash: str) -> Kept | None:
    for name, path, record in songs.entries():
        if record.sound_hash == sound_hash:
            return Kept(name, path, new=False)
    return None


def keep(
    source: Path,
    name: str | None,
    *,
    licence: str | None = None,
    credit: str | None = None,
    cleared: bool | None = None,
) -> Kept:
    refuse_linked_library()
    source = source.expanduser().resolve()
    songs.check_source(source)
    if name is not None:
        songs.check_name(name)
    songs.folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        scratch = Path(work).resolve()
        flac = scratch / "song.flac"
        to_flac(source, flac)
        sound = hash_sound(flac)
        if found := find_kept(sound):
            return found
        if name is not None:
            refuse_taken(name)
        facts = song_facts(flac)
        with locked(songs.lock):
            if found := find_kept(sound):
                return found
            name = free_name(name, source)
            record = KeptSong(
                source=source.name,
                added=datetime.now().astimezone(),
                sound_hash=sound,
                licence=licence,
                credit=credit,
                cleared=cleared,
                **facts._asdict(),
            )
            target = songs.folder / f"{name}.flac"
            write_with_record(target, record, lambda to: os.replace(flac, to))
    return Kept(name, target, new=True)


def take(folder: Folder, source: Path, name: str | None) -> Kept:
    refuse_claude_outside(folder, source)
    kept = keep(source, name)
    place_song(folder, kept.path, kept.name)
    return kept


def take_kept(folder: Folder, name: str) -> None:
    refuse_linked_library()
    path = songs.path(name)
    if path is None:
        raise UserError(
            f"There is no song called {name}. Fix: choose from "
            f"{', '.join(songs.names()) or 'none yet'} (pmag songs), or pmag song <file>"
        )
    read_kept(path)
    place_song(folder, path, name)


def placed(folder: Folder) -> PlacedSong | None:
    source = load_source(folder)
    path = source and songs.path(source.kept)
    if not source or not path:
        return None
    try:
        record = read_kept(path)
    except UserError:
        return None
    if file_hash(path) != source.file_hash:
        return None
    return PlacedSong(source.kept, record)


def known_beats(folder: Folder) -> BeatTimes | None:
    found = placed(folder)
    return (found.record.beats, found.record.downbeats) if found else None


def placed_facts(folder: Folder) -> dict[str, Any] | None:
    found = placed(folder)
    return {"name": found.name} | said_facts(found.record) if found else None


def said_facts(record: KeptSong) -> dict[str, Any]:
    return record.model_dump(include={"licence", "credit", "cleared"})


def set_song(
    name: str,
    *,
    licence: str | None,
    credit: str | None,
    cleared: bool | None,
) -> KeptSong:
    refuse_claude(
        "Only the user says where a song may be used and whether it may be posted. "
        f"Fix: ask them to run pmag songs set {name} --cleared in their own terminal."
    )
    said = {"licence": licence, "credit": credit, "cleared": cleared}
    return edit_song(
        name,
        lambda record: record.model_copy(
            update={key: value for key, value in said.items() if value is not None}
        ),
    )


def edit_song(name: str, change: Callable[[KeptSong], KeptSong]) -> KeptSong:
    refuse_linked_library()
    with locked(songs.lock):
        path = songs.check(name)
        changed = change(read_kept(path))
        changed.save(record_file(path))
    return changed


def describe_song(
    name: str, tags: list[str], description: str | None, *, clear_tags: bool
) -> KeptSong:
    return edit_song(
        name,
        lambda record: described(record, tags, description, clear_tags=clear_tags),
    )


def listen_to_song(name: str, *, again: bool) -> KeptSong:
    refuse_linked_library()
    path = songs.check(name)
    record = read_kept(path)
    if record.heard is not None and not again:
        return record
    labels = heard_labels(path)
    return edit_song(name, lambda kept: kept.model_copy(update={"heard": labels}))


def song_row(name: str, record: KeptSong) -> dict[str, Any]:
    return {
        "name": name,
        "source": record.source,
        "length": record.length,
        "tempo": record.tempo,
        "bars": len(record.bands.split()),
        "bands": record.bands,
        "licence": record.licence,
        "credit": record.credit,
        "cleared": record.cleared,
        "tags": record.tags,
        "description": record.description,
        "heard": record.heard,
    }


def list_songs() -> list[dict[str, Any]]:
    return [song_row(name, record) for name, _, record in songs.entries()]
