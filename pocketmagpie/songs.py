import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

from pydantic import AwareDatetime

from pocketmagpie.library import (
    MOST_NAME_LENGTH,
    Library,
    name_rule,
    record_file,
    write_with_record,
)
from pocketmagpie.song import (
    BeatTimes,
    load_source,
    place_song,
    refuse_outside,
    song_facts,
    to_flac,
)
from pocketmagpie.state import (
    AUDIO,
    VIDEO,
    Folder,
    Seconds,
    State,
    UserError,
    file_hash,
    locked,
    refuse_claude,
    refuse_claude_import,
    tilde,
)
from pocketmagpie.tools import run_tool

SONG_NAME = name_rule("a-z0-9_")
SONG_SOURCES = AUDIO | VIDEO
MOST_SOURCE_BYTES = 16 * 2**30
FALLBACK_NAME = "song"


class KeptSong(State):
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
    record = record_file(path)
    # Only a plain record is read, so a link can't show another file's text.
    if not record.is_symlink() and record.is_file():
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

    @property
    def beats(self) -> BeatTimes:
        return self.record.beats, self.record.downbeats

    def facts(self) -> dict[str, Any]:
        return {"name": self.name} | said_facts(self.record)


def refuse_linked_library() -> None:
    # A linked songs folder would let a kept song, or its record, be read from or
    # written to wherever the link leads.
    if songs.folder.is_symlink():
        raise UserError(f"{tilde(songs.folder)} is a link. Fix: remove the link")


def save_kept(name: str, record: KeptSong) -> None:
    record.save(songs.folder / f"{name}.json")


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
        to_flac(source, flac, scratch)
        sound = hash_sound(flac)
        with locked(songs.lock):
            if found := find_kept(sound):
                return found
            if name is not None:
                refuse_taken(name)
        record = KeptSong(
            source=source.name,
            added=datetime.now().astimezone(),
            sound_hash=sound,
            licence=licence,
            credit=credit,
            cleared=cleared,
            **song_facts(flac)._asdict(),
        )
        with locked(songs.lock):
            if found := find_kept(sound):
                return found
            name = free_name(name, source)
            target = songs.folder / f"{name}.flac"
            write_with_record(target, record, lambda to: os.replace(flac, to))
    return Kept(name, target, new=True)


def take(folder: Folder, source: Path, name: str | None) -> Kept:
    refuse_outside(folder, source)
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
    if not source or not path or file_hash(path) != source.file_hash:
        return None
    try:
        return PlacedSong(source.kept, read_kept(path))
    except UserError:
        return None


def known_beats(folder: Folder) -> BeatTimes | None:
    found = placed(folder)
    return found.beats if found else None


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
    refuse_linked_library()
    said = {"licence": licence, "credit": credit, "cleared": cleared}
    with locked(songs.lock):
        record = read_kept(songs.check(name))
        changed = record.model_copy(
            update={key: value for key, value in said.items() if value is not None}
        )
        save_kept(name, changed)
    return changed


def add_song_to_library(
    source: Path,
    name: str | None,
    *,
    licence: str | None,
    credit: str | None,
    cleared: bool | None,
) -> Kept:
    refuse_claude_import("songs")
    return keep(source, name, licence=licence, credit=credit, cleared=cleared)


def song_row(name: str, path: Path, record: KeptSong) -> dict[str, Any]:
    return {
        "name": name,
        "file": tilde(path),
        "source": record.source,
        "added": record.added.date().isoformat(),
        "length": record.length,
        "tempo": record.tempo,
        "bars": len(record.bands.split()),
        "bands": record.bands,
        "licence": record.licence,
        "credit": record.credit,
        "cleared": record.cleared,
    }


def list_songs() -> list[dict[str, Any]]:
    return [song_row(*entry) for entry in songs.entries()]
