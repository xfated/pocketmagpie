import json
import shutil
import sys
import tarfile
import tempfile
import wave
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from typing import Any, Literal, NamedTuple

import numpy as np

from pocketmagpie import localmodel, tools
from pocketmagpie.download import download_pinned
from pocketmagpie.localmodel import ModelList
from pocketmagpie.song import LONGEST_SECONDS, Samples
from pocketmagpie.state import (
    Folder,
    HealthSettings,
    Seconds,
    UserError,
    file_sha256,
    locked,
    refuse_own_link,
    short_fingerprint,
)

MODEL_FOLDER = Path("~/.pocketmagpie/models/stems")
MODEL_LIST = Path(__file__).parent / "engines/stems_models.json"
KIM_FILE = "MelBandRoformer.ckpt"
SPLEETER_URL = (
    "https://github.com/deezer/spleeter/releases/download/v1.4.0/4stems.tar.gz"
)
SPLEETER_ARCHIVE_BYTES = 146_308_147
SPLEETER_ARCHIVE_SHA256 = (
    "3adb4a50ad4eb18c7c4d65fcf4cf2367a07d48408a5eb7d03cd20067429dfaa8"
)
SPLEETER_FILE = "model.data-00000-of-00001"
SPLEETER_SHA256 = "3823e0ef50835cca3907c386dc9667a6a9af77b40a20c3ab845a8d6c9592255d"
# Run as a separate program: ending it is the only way to give its memory back.
ENGINE = Path(__file__).parent / "engines/stems_torch.py"
MODEL_NAME = "song splitter"
FETCH_COMMAND = "pmag models fetch stems"
MISSING = f"The models that split songs are missing. Fix: {FETCH_COMMAND}"
NEEDS_PROJECT = (
    "The parts of a song are kept in the open project. Fix: pmag open <folder>"
)
ONE_SONG = (
    "Songs are only split when a mix uses two or more. Fix: use the whole song, or add "
    "a layer of another song"
)
SPLIT_RATE = 44100
# Half a window of engines/stems_torch.py: change both together.
CELL_FRAMES = {"kim": 176_400, "spleeter": 262_144}
RULES_VERSION = 1
FRAME_BYTES = 4
WAV_HEADER_BYTES = 44
# A window of Kim took 10 to 17 s on 4 processors.
SECONDS_PER_WINDOW = 60
START_SECONDS = 60
LOCK_PATIENCE = 600

Stem = Literal["voice", "music", "drums", "bass", "rest", "music_without_drums"]
Model = Literal["kim", "spleeter"]


class Source(NamedTuple):
    model: Model
    name: str


KIM_VOICE = Source("kim", "voice")
DRUMS = Source("spleeter", "drums")
BASS = Source("spleeter", "bass")
SINGLE_SOURCE_STEMS: dict[Stem, Source] = {
    "voice": KIM_VOICE,
    "drums": DRUMS,
    "bass": BASS,
}
SONG_WITHOUT: dict[Stem, tuple[Source, ...]] = {
    "music": (KIM_VOICE,),
    "music_without_drums": (KIM_VOICE, DRUMS),
    "rest": (KIM_VOICE, DRUMS, BASS),
}


class SongSound(NamedTuple):
    path: Path
    sound_hash: str
    made_from: frozenset[str] = frozenset()


class Wanted(NamedTuple):
    song: str
    stem: Stem
    start: Seconds
    end: Seconds


class SongAndVoice(NamedTuple):
    song: Samples
    voice: Samples


def model_list() -> ModelList:
    return ModelList.load(MODEL_LIST)


def weights() -> dict[Model, Path]:
    folder = MODEL_FOLDER.expanduser()
    return {"kim": folder / KIM_FILE, "spleeter": folder / SPLEETER_FILE}


def _weights_sha256(model: Model) -> str:
    return model_list().files[KIM_FILE] if model == "kim" else SPLEETER_SHA256


def models_ready() -> bool:
    return all(path.is_file() for path in weights().values())


def _require_models() -> None:
    if not models_ready():
        raise UserError(MISSING)


def fetch_models() -> None:
    folder = MODEL_FOLDER.expanduser()
    localmodel.download_files(model_list(), folder, MODEL_NAME, FETCH_COMMAND)
    _fetch_spleeter(folder / SPLEETER_FILE)


def _fetch_spleeter(target: Path) -> None:
    refuse_own_link(target)
    if target.is_file() and file_sha256(target) == SPLEETER_SHA256:
        return
    target.unlink(missing_ok=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".fetch-") as made:
            archive, part = Path(made, "4stems.tar.gz"), Path(made, SPLEETER_FILE)
            download_pinned(
                SPLEETER_URL,
                archive,
                SPLEETER_ARCHIVE_SHA256,
                SPLEETER_ARCHIVE_BYTES,
                FETCH_COMMAND,
            )
            _copy_one_member(archive, SPLEETER_FILE, part)
            if file_sha256(part) != SPLEETER_SHA256:
                raise UserError(
                    f"The unpacked {SPLEETER_FILE} is not the pinned file, so it was "
                    f"not kept. Fix: run {FETCH_COMMAND} again, and if it keeps "
                    "happening, ask the builder to check the pin"
                )
            part.replace(target)
    except (OSError, HTTPException, tarfile.TarError, KeyError) as error:
        raise UserError(
            f"The {MODEL_NAME} could not be downloaded ({error}). Fix: check the "
            f"internet connection and disk space, then run: {FETCH_COMMAND}"
        ) from None


def _copy_one_member(archive: Path, name: str, target: Path) -> None:
    # Never extractall: a member of an archive can name any path on the disk.
    with tarfile.open(archive) as packed:
        member = packed.extractfile(name)
        if member is None:
            raise KeyError(name)
        with member, target.open("wb") as out:
            shutil.copyfileobj(member, out)


def refuse_one_song(songs: Mapping[str, SongSound]) -> None:
    originals = [song.made_from or {song.sound_hash} for song in songs.values()]
    if len(frozenset().union(*originals)) < 2:
        raise UserError(ONE_SONG)


def cache_place(folder: Folder, sound_hash: str, model: Model) -> Path:
    key = [sound_hash, _weights_sha256(model), RULES_VERSION]
    return folder.state / "cache/song-stems" / short_fingerprint(key)


def _cell_file(place: Path, name: str, number: int) -> Path:
    return place / f"{name}-{number:05d}.wav"


def _is_cell(path: Path, model: Model) -> bool:
    size = WAV_HEADER_BYTES + CELL_FRAMES[model] * FRAME_BYTES
    return not path.is_symlink() and path.is_file() and path.stat().st_size == size


def _frame(time: Seconds) -> int:
    return round(time * SPLIT_RATE)


def _cells(model: Model, first: int, last: int) -> range:
    half = CELL_FRAMES[model]
    return range(first // half, -(-last // half)) if last > first else range(0)


def _read_cell(path: Path) -> Samples:
    with wave.open(str(path), "rb") as cell:
        pairs = np.frombuffer(cell.readframes(cell.getnframes()), "<i2")
    return pairs.reshape(-1, 2).astype(np.float32) / np.float32(32768)


def _from_cells(
    place: Path, source: Source, first: int, last: int, length: int
) -> Samples:
    found = np.zeros((max(last - first, 0), 2), np.float32)
    low, high = max(first, 0), min(last, length)
    half = CELL_FRAMES[source.model]
    for number in _cells(source.model, low, high):
        cell = _read_cell(_cell_file(place, source.name, number))
        start = number * half
        begins, ends = max(low, start), min(high, start + half)
        found[begins - first : ends - first] = cell[begins - start : ends - start]
    return found


@dataclass(frozen=True)
class Split:
    places: dict[tuple[str, Model], Path]
    lengths: dict[str, int]
    decoded_songs: dict[str, Samples]

    def samples(self, song: str, stem: Stem, start: Seconds, end: Seconds) -> Samples:
        first, last = _frame(start), _frame(end)

        def part(source: Source) -> Samples:
            place = self.places[song, source.model]
            return _from_cells(place, source, first, last, self.lengths[song])

        if stem in SINGLE_SOURCE_STEMS:
            return part(SINGLE_SOURCE_STEMS[stem])
        found = np.zeros((max(last - first, 0), 2), np.float32)
        low, high = max(first, 0), min(last, self.lengths[song])
        if high > low:
            found[low - first : high - first] = self.decoded_songs[song][low:high]
        for source in SONG_WITHOUT[stem]:
            found -= part(source)
        return found


def _decode(path: Path, into: Path) -> int:
    tools.run_tool(
        *("ffmpeg", "-t", str(LONGEST_SECONDS), "-i", path, "-map", "0:a:0"),
        *("-ar", str(SPLIT_RATE), "-ac", "2", "-f", "f32le"),
        output=into,
        folder=into.parent,
        timeout=300,
    )
    return into.stat().st_size // (2 * FRAME_BYTES)


def _read_stereo(path: Path) -> Samples:
    return np.fromfile(path, np.float32).reshape(-1, 2)


Cells = dict[int, set[str]]


def _run_of(sound: Path, model: Model, place: Path, cells: Cells) -> dict[str, Any]:
    return {
        "sound": str(sound),
        "model": model,
        "cells": [
            {
                "number": number,
                "files": {
                    name: str(_cell_file(place, name, number)) for name in sorted(names)
                },
            }
            for number, names in sorted(cells.items())
        ],
    }


def _windows(one_run: dict[str, Any]) -> int:
    numbers = [cell["number"] for cell in one_run["cells"]]
    return len({window for number in numbers for window in (number - 1, number)})


def _run_program(
    runs: list[dict[str, Any]],
    scratch: Path,
    limits: HealthSettings,
    run: Callable[..., None],
) -> None:
    request = scratch / "request.json"
    paths = {model: str(path) for model, path in weights().items()}
    request.write_text(json.dumps(paths | {"runs": runs}))
    localmodel.run_model(
        run,
        [Path(sys.executable), ENGINE, request],
        what=MODEL_NAME,
        failure="could not split",
        timeout=START_SECONDS + SECONDS_PER_WINDOW * sum(map(_windows, runs)),
        scratch=scratch,
        settings=limits,
    )


def _missing(place: Path, model: Model, cells: Cells) -> Cells:
    found = {
        number: {
            name
            for name in names
            if not _is_cell(_cell_file(place, name, number), model)
        }
        for number, names in cells.items()
    }
    return {number: names for number, names in found.items() if names}


def _sources(stem: Stem) -> tuple[Source, ...]:
    if stem in SINGLE_SOURCE_STEMS:
        return (SINGLE_SOURCE_STEMS[stem],)
    return SONG_WITHOUT[stem]


def _needed_cells(
    wanted: Sequence[Wanted], lengths: dict[str, int]
) -> dict[tuple[str, Model], Cells]:
    needed: dict[tuple[str, Model], Cells] = {}
    for song, stem, start, end in wanted:
        first, last = max(_frame(start), 0), min(_frame(end), lengths[song])
        for model, name in _sources(stem):
            cells = needed.setdefault((song, model), {})
            for number in _cells(model, first, last):
                cells.setdefault(number, set()).add(name)
    return needed


def split(
    folder: Folder | None,
    wanted: Sequence[Wanted],
    songs_of_the_mix: Mapping[str, SongSound],
    limits: HealthSettings,
    run: Callable[..., None] = tools.run_program,
) -> Split:
    refuse_one_song(songs_of_the_mix)
    if folder is None:
        raise UserError(NEEDS_PROJECT)
    _require_models()
    with tempfile.TemporaryDirectory(prefix="pmag-stems-") as made:
        scratch = Path(made).resolve()
        names = list(dict.fromkeys(each.song for each in wanted))
        decoded = {name: scratch / f"{n}.f32" for n, name in enumerate(names)}
        lengths = {
            name: _decode(songs_of_the_mix[name].path, decoded[name]) for name in names
        }
        needed = _needed_cells(wanted, lengths)
        places = {
            (song, model): cache_place(folder, songs_of_the_mix[song].sound_hash, model)
            for song, model in needed
        }
        lock = folder.state / "cache/song-stems/split.lock"
        with locked(lock, LOCK_PATIENCE, while_waiting=tools.stop_if_asked):
            runs = []
            for (song, model), cells in needed.items():
                place = places[song, model]
                refuse_own_link(place)
                if absent := _missing(place, model, cells):
                    place.mkdir(parents=True, exist_ok=True)
                    runs.append(_run_of(decoded[song], model, place, absent))
            if runs:
                _run_program(runs, scratch, limits, run)
        subtracted = {each.song for each in wanted if each.stem in SONG_WITHOUT}
        decoded_songs = {name: _read_stereo(decoded[name]) for name in subtracted}
    return Split(places, lengths, decoded_songs)


def spleeter_voices(
    songs: Mapping[str, SongSound],
    limits: HealthSettings,
    run: Callable[..., None] = tools.run_program,
) -> dict[str, SongAndVoice]:
    _require_models()
    with tempfile.TemporaryDirectory(prefix="pmag-stems-") as made:
        scratch = Path(made).resolve()
        lengths, runs = {}, []
        for n, (name, song) in enumerate(songs.items()):
            decoded = scratch / f"{n}.f32"
            lengths[name] = _decode(song.path, decoded)
            place = scratch / f"{n}"
            place.mkdir()
            cells = _cells("spleeter", 0, lengths[name])
            named = {number: {"voice"} for number in cells}
            runs.append(_run_of(decoded, "spleeter", place, named))
        _run_program(runs, scratch, limits, run)
        voice = Source("spleeter", "voice")
        return {
            name: SongAndVoice(
                _read_stereo(scratch / f"{n}.f32"),
                _from_cells(scratch / f"{n}", voice, 0, lengths[name], lengths[name]),
            )
            for n, name in enumerate(songs)
        }
