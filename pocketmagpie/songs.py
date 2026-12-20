import os
import re
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

from pydantic import AwareDatetime

from pocketmagpie.library import MOST_NAME_LENGTH, Library, name_rule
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
    audio: str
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
    record: KeptSong
    new: bool


def _record_file(path: Path) -> Path:
    return path.with_suffix(".json")


def read_kept(path: Path) -> KeptSong:
    record = _record_file(path)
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


def _lock() -> Path:
    return songs.folder.parent / f"{songs.folder_name}.lock"


def save_kept(name: str, record: KeptSong) -> None:
    record.save(songs.folder / f"{name}.json")


def audio_hash(flac: Path) -> str:
    printed = run_tool(
        "ffmpeg", "-i", flac, "-map", "0:a:0", "-f", "hash", "-hash", "sha256"
    )
    found = re.search(rb"SHA256=([0-9a-f]{64})", printed)
    if not found:
        raise UserError(f"{flac.name} can't be read as sound")
    return f"sha256:{found[1].decode()}"


def _taken(name: str) -> bool:
    return songs.path(name) is not None or (songs.folder / f"{name}.json").exists()


def _check_name(name: str) -> None:
    if not re.fullmatch(SONG_NAME, name):
        raise UserError(
            f"The name {name!r} is not allowed. Fix: --name with 1 to "
            f"{MOST_NAME_LENGTH} {songs.name_help}"
        )


def free_name(wanted: str | None, source: Path) -> str:
    if wanted is not None:
        _check_name(wanted)
        if _taken(wanted):
            raise UserError(
                f"The name {wanted} is already used. Fix: choose another --name"
            )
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


def find_kept(audio: str) -> Kept | None:
    for name, path, record in songs.entries():
        if record.audio == audio:
            return Kept(name, path, record, new=False)
    return None


def _kept_song(source: Path, audio: str, flac: Path, **said: Any) -> KeptSong:
    facts = song_facts(flac)
    return KeptSong(
        source=source.name,
        added=datetime.now().astimezone(),
        audio=audio,
        length=facts.length,
        tempo=facts.tempo,
        beats=facts.beats,
        downbeats=facts.downbeats,
        bands=facts.bands,
        **said,
    )


def keep(
    source: Path,
    name: str | None,
    *,
    licence: str | None = None,
    credit: str | None = None,
    cleared: bool | None = None,
) -> Kept:
    songs.check_source(source)
    if name is not None:
        _check_name(name)
    songs.folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        scratch = Path(work).resolve()
        flac = scratch / "song.flac"
        to_flac(source, flac, scratch)
        audio = audio_hash(flac)
        with locked(_lock()):
            if found := find_kept(audio):
                return found
        record = _kept_song(
            source, audio, flac, licence=licence, credit=credit, cleared=cleared
        )
        with locked(_lock()):
            if found := find_kept(audio):
                return found
            name = free_name(name, source)
            target = songs.folder / f"{name}.flac"
            save_kept(name, record)
            try:
                os.replace(flac, target)
            except BaseException:
                _record_file(target).unlink(missing_ok=True)
                raise
    return Kept(name, target, record, new=True)


def take(folder: Folder, source: Path, name: str | None) -> Kept:
    refuse_outside(folder, source)
    kept = keep(source.expanduser().resolve(), name)
    place_song(folder, kept.path, kept.name)
    return kept


def take_kept(folder: Folder, name: str) -> Kept:
    path = songs.check(name)
    place_song(folder, path, name)
    return Kept(name, path, read_kept(path), new=False)


def _kept_for(folder: Folder) -> Kept | None:
    source = load_source(folder)
    path = source and songs.path(source.kept)
    if not source or not path or file_hash(path) != source.audio:
        return None
    try:
        return Kept(source.kept, path, read_kept(path), new=False)
    except UserError:
        return None


def known_beats(folder: Folder) -> BeatTimes | None:
    kept = _kept_for(folder)
    return (kept.record.beats, kept.record.downbeats) if kept else None


def kept_facts(folder: Folder) -> dict[str, Any] | None:
    kept = _kept_for(folder)
    if not kept:
        return None
    facts = kept.record.model_dump(include={"licence", "credit", "cleared"})
    return {"name": kept.name} | facts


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
    with locked(_lock()):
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
    return keep(
        source.expanduser().resolve(),
        name,
        licence=licence,
        credit=credit,
        cleared=cleared,
    )


def song_row(name: str, path: Path, record: KeptSong) -> dict[str, Any]:
    return {
        "name": name,
        "file": tilde(path),
        "source": record.source,
        "added": record.added.date().isoformat(),
        "length": round(record.length, 3),
        "tempo": record.tempo,
        "bars": len(record.bands.split()),
        "bands": record.bands,
        "licence": record.licence,
        "credit": record.credit,
        "cleared": record.cleared,
    }


def list_songs() -> list[dict[str, Any]]:
    return [song_row(*entry) for entry in songs.entries()]
