import math
import os
import re
from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import Annotated, Any, Literal, NamedTuple

import numpy as np
from numpy.typing import NDArray
from pydantic import (
    BeforeValidator,
    Field,
    PlainSerializer,
    SerializationInfo,
    ValidationInfo,
)

from pocketmagpie.library import hash_of
from pocketmagpie.project import SongSettings, project_settings
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import (
    Folder,
    HitsSettings,
    Seconds,
    State,
    Step,
    UserError,
    actor,
    add_own_file,
    ask_user_to,
    file_hash,
    frame_at,
    locked,
    note_change,
    refuse_claude,
    refuse_links,
)
from pocketmagpie.tools import run_tool

Band = Literal["low", "mid", "high"]
Samples = NDArray[np.float32]


def mean_power(samples: np.ndarray) -> float:
    return float(np.mean(np.square(samples, dtype=np.float64))) if len(samples) else 0


BeatTimes = tuple[list[Seconds], list[Seconds]]

RATE = 22050  # Samples per second that beat_this expects.
PEAKS_PER_SECOND = 50
LONGEST_SECONDS = 60 * 60
FLAC_RATE = 48000
# Chosen on one real song whose beats were 42 ms late against its hits.
FARTHEST_HIT_OF_A_BEAT: Seconds = 0.08
FEWEST_BEATS_WITH_A_HIT = 8
LEAST_SHARE_WITH_A_HIT = 0.25
MOST_SPREAD_OF_A_LAG: Seconds = 0.015
LEAST_LAG_WORTH_MOVING: Seconds = 0.015


class Bar(State):
    start: float
    end: float
    energy: float
    band: Band


class Song(State):
    duration: float
    beats: list[float]
    downbeats: list[float]
    bars: list[Bar] = Field(min_length=1)
    beats_moved: Seconds = 0
    audio: str | None = None


class SongSource(State):
    kept: str
    file_hash: str
    from_reference: str | None = None


class SongFacts(NamedTuple):
    beats: list[Seconds]
    downbeats: list[Seconds]
    length: Seconds
    tempo: float | None
    bands: str


class Waveform(State):
    peaks_per_second: int
    peaks: list[float]


def reel_seconds(
    text: str, option: str, beat_time: Callable[[float], Seconds]
) -> Seconds:
    try:
        time = beat_time(float(text[:-1])) if text.endswith("b") else float(text)
    except ValueError as error:
        raise _no_reel_time(option, text, str(error)) from None
    if not math.isfinite(time) or time < 0:
        raise _no_reel_time(option, text, "it is not a number from 0")
    return time


def _no_reel_time(option: str, text: str, why: str) -> UserError:
    return UserError(
        f"{option} {text} isn't a time in the reel: {why}. Fix: give seconds from 0 "
        "such as 12.5, or a beat such as 16b"
    )


@dataclass(frozen=True)
class Beats:
    times: list[Seconds]
    fps: float
    steps: int
    heard_from: Seconds = 0

    @classmethod
    def counted(cls, song: Song, start: float) -> list[float]:
        return [b for b in song.beats if b >= start - 0.1 - 1e-9]

    @classmethod
    def of(cls, song: Song, settings: SongSettings, fps: float) -> "Beats":
        times = [b - settings.reel_start for b in cls.counted(song, settings.start)]
        return cls(times, fps, settings.steps_per_beat, settings.delay)

    def time(self, number: float) -> float:
        if not 0 <= number <= len(self.times) - 1:
            last = len(self.times) - 1
            raise ValueError(
                f"the reel has beats 0b to {last}b"
                if self.times
                else "the reel has no beats"
            )
        whole = int(number)
        after = self.times[min(whole + 1, len(self.times) - 1)]
        at = self.times[whole] + (number - whole) * (after - self.times[whole])
        return max(self.heard_from, at)

    @cached_property
    def step_frames(self) -> list[int]:
        return [
            frame_at(self.time(step / self.steps), self.fps)
            for step in range(self.steps * (len(self.times) - 1) + 1)
        ]

    def steps_at(self, times: Sequence[float]) -> list[Fraction | None]:
        found: list[Fraction | None] = []
        for time in times:
            frame = frame_at(time, self.fps)
            index = bisect_left(self.step_frames, frame)
            on_step = index < len(self.step_frames) and self.step_frames[index] == frame
            found.append(Fraction(index, self.steps) if on_step else None)
        return found

    def name(self, time: float) -> str | None:
        [step] = self.steps_at([time])
        return None if step is None else beat_name(step)

    def exact_name(self, time: float) -> str | None:
        [step] = self.steps_at([time])
        if step is None:
            return None
        drift = abs(self.time(float(step)) - time)
        return beat_name(step) if drift <= SAVED_TIME_DRIFT_SECONDS else None


def beat_name(step: Fraction) -> str:
    return f"{float(step):g}b"


LONGEST_TIME_SECONDS = 86400
SAVED_TIME_DRIFT_SECONDS = 1e-5


def read_length(value: Any, info: ValidationInfo) -> Any:
    if isinstance(value, bool):
        raise ValueError("must be seconds or beats such as '2 beats'")  # noqa: TRY004
    if not isinstance(value, str):
        return value
    found = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?) beats?", value)
    if not found or not info.context:
        raise ValueError("must be seconds or beats such as '2 beats'")
    times = info.context.times
    if len(times) < 2:
        raise ValueError("the song has only one beat, so use seconds")
    return round(float(found[1]) * beat_of(times), 6)


def _read_time(value: Any, info: ValidationInfo) -> Any:
    if isinstance(value, bool):
        raise ValueError("must be a number or a beat")  # noqa: TRY004
    if not isinstance(value, str):
        return value
    if not value.endswith("b"):
        raise ValueError("must be a number or a beat such as 4b")
    if not info.context:
        return value
    return info.context.time(float(value[:-1]))


def _write_time(value: float, info: SerializationInfo) -> float | str:
    return (info.context and info.context.name(value)) or value


def _write_exact_time(value: float, info: SerializationInfo) -> float | str:
    return (info.context and info.context.exact_name(value)) or value


Time = Annotated[
    float,
    Field(ge=0, le=LONGEST_TIME_SECONDS),
    BeforeValidator(_read_time),
    PlainSerializer(_write_time),
]
ExactTime = Annotated[
    float,
    Field(ge=0, le=LONGEST_TIME_SECONDS),
    BeforeValidator(_read_time),
    PlainSerializer(_write_exact_time),
]


def song_path(folder: Folder) -> Path:
    return folder.artifacts / "audio/song.flac"


def _song_file(folder: Folder, name: str) -> Path:
    path = folder.artifacts / name
    if not path.exists():
        raise UserError("There is no song. Fix: pmag song <file>")
    return path


def load_song(folder: Folder) -> Song:
    return Song.load(_song_file(folder, "beats.json"))


def load_waveform(folder: Folder) -> Waveform:
    return Waveform.load(_song_file(folder, "waveform.json"))


def beat_of(beats: Sequence[Seconds]) -> Seconds:
    return float(median(b - a for a, b in pairwise(beats)))


def tempo_of(beats: Sequence[Seconds]) -> float:
    return round(60 / beat_of(beats), 1)


def song_step(folder: Folder) -> Step:
    def inputs() -> dict[str, str]:
        path = song_path(folder)
        offset = project_settings(folder).song.downbeat_offset
        return {
            "audio/song.flac": file_hash(path) if path.exists() else "missing",
            "song.downbeat_offset": str(offset),
        }

    return Step("song", folder.artifacts / "stamps", inputs)


def song_source(folder: Folder, source: Path) -> Path:
    source = source.expanduser()
    if actor() == "claude":
        source = folder.root / source
        # Checked before anything touches the disk, and the message names no path, so Claude
        # can't learn whether a file outside the folder exists or where a link leads.
        inside = Path(os.path.abspath(source)).is_relative_to(folder.root)
        if not inside or not source.resolve().is_relative_to(folder.root):
            refuse_claude(
                "Claude takes a song only from a file inside the open folder. "
                f"Fix: {ask_user_to('song <file>')}."
            )
    return source


def to_flac(source: Path, output: Path) -> None:
    probed = probe_sound(source)
    track = best_track(probed)
    if not track:
        raise UserError(f"{source.name} has no sound that can be used.")
    length = float(probed["format"].get("duration", 0))
    # ffmpeg's own change from mono to stereo makes it quieter.
    stereo = ["-af", "pan=stereo|c0=c0|c1=c0"] if track.channels == 1 else ["-ac", "2"]
    run_tool(
        *("ffmpeg", "-t", str(LONGEST_SECONDS), "-i", source),
        *("-map", f"0:a:{track.number}", *stereo),
        *("-ar", str(FLAC_RATE), "-c:a", "flac"),
        output=output,
        folder=output.parent,
        timeout=60 + min(length, LONGEST_SECONDS),
    )


def _source_path(folder: Folder) -> Path:
    return folder.artifacts / "audio/song.json"


def place_song(
    folder: Folder, flac: Path, kept: str, from_reference: str | None = None
) -> None:
    output = song_path(folder)
    with locked(song_step(folder).lock):
        refuse_links(output)
        before = file_hash(output) if output.exists() else None
        add_own_file(flac, output)
        placed = file_hash(output)
        if placed != before:
            note_change(output)
        SongSource(kept=kept, file_hash=placed, from_reference=from_reference).save(
            _source_path(folder)
        )


def load_source(folder: Folder) -> SongSource | None:
    path, song = _source_path(folder), song_path(folder)
    if path.is_symlink() or not path.is_file() or not song.is_file():
        return None
    try:
        found = SongSource.load(path)
    except UserError:
        return None
    return found if found.file_hash == hash_of(song) else None


def decode_song(path: Path) -> Samples:
    raw = run_tool(
        "ffmpeg",
        "-t",
        str(LONGEST_SECONDS),
        "-i",
        path,
        "-ar",
        str(RATE),
        # The samples are read as left and right pairs, and a mono file would stay mono.
        "-ac",
        "2",
        "-f",
        "f32le",
    )
    return np.frombuffer(raw, np.float32).reshape(-1, 2).mean(axis=1)


def song_facts(samples: Samples) -> SongFacts:
    beats, downbeats = find_beats(samples)
    found = measure(samples, beats, shift(beats, downbeats, 0))
    gaps = np.diff(beats)
    tempo = round(60 / float(np.median(gaps)), 1) if len(gaps) else None
    bands = " ".join(bar.band for bar in found.bars)
    return SongFacts(beats, downbeats, found.duration, tempo, bands)


def analysis_path(folder: Folder) -> Path:
    return folder.artifacts / "beats.json"


def _saved_analysis(folder: Folder) -> Song | None:
    path = analysis_path(folder)
    if not path.exists():
        return None
    try:
        saved = Song.load(path)
    except UserError:
        return None
    stamp = song_step(folder).stamp()
    if not saved.audio and stamp and stamp.result == "ok":
        saved.audio = stamp.inputs.get("audio/song.flac")
    return saved


def _write_audio_while_the_stamp_proves_it(folder: Folder) -> None:
    if saved := _saved_analysis(folder):
        saved.save(analysis_path(folder))


def analysis_of_placed_song(folder: Folder) -> Song | None:
    saved, path = _saved_analysis(folder), song_path(folder)
    if not saved or not path.exists() or saved.audio != file_hash(path):
        return None
    return saved


def analyse_song(
    folder: Folder,
    known: Callable[[], BeatTimes | None] | None = None,
    *,
    afresh: bool = False,
) -> Song:
    path = song_path(folder)
    if not path.exists():
        raise UserError("No song yet. Fix: pmag song <file>")

    def work() -> tuple[Song, list[Path]]:
        _write_audio_while_the_stamp_proves_it(folder)
        samples = decode_song(path)
        beats, downbeats = (known and known()) or find_beats(samples)
        offset = project_settings(folder).song.downbeat_offset
        before = None if afresh else analysis_of_placed_song(folder)
        moved = before.beats_moved if before else lag_on_hits(beats, samples)
        beats, downbeats = later_by(moved, beats), later_by(moved, downbeats)
        song = measure(samples, beats, shift(beats, downbeats, offset))
        song.beats_moved = moved
        song.audio = file_hash(path)
        made = [analysis_path(folder), folder.artifacts / "waveform.json"]
        song.save(made[0])
        waveform(samples).save(made[1])
        return song, made

    return song_step(folder).run(work)


def lag_on_hits(beats: Sequence[Seconds], samples: Samples) -> Seconds:
    from pocketmagpie.sound.onsets import loud_hits

    hits = loud_hits(samples, HitsSettings().least_db)
    return lag_of_beats(beats, [each.at for each in hits])


def lag_of_beats(beats: Sequence[Seconds], hits: Sequence[Seconds]) -> Seconds:
    if not hits:
        return 0
    times = np.asarray(hits)
    nearest = [float(times[np.argmin(np.abs(times - beat))] - beat) for beat in beats]
    near = [lag for lag in nearest if abs(lag) <= FARTHEST_HIT_OF_A_BEAT]
    least = max(FEWEST_BEATS_WITH_A_HIT, LEAST_SHARE_WITH_A_HIT * len(beats))
    if len(near) < least:
        return 0
    lag = median(near)
    spread = median(abs(each - lag) for each in near)
    if spread > MOST_SPREAD_OF_A_LAG or abs(lag) < LEAST_LAG_WORTH_MOVING:
        return 0
    return round(lag, 3)


def later_by(seconds: Seconds, times: list[Seconds]) -> list[Seconds]:
    return [max(0.0, round(time + seconds, 3)) for time in times]


class NoBeats(UserError):
    pass


def find_beats(samples: Samples) -> BeatTimes:
    # Imported here because loading torch would slow down every other command.
    from beat_this.inference import Audio2Beats

    from pocketmagpie.models import beat_model

    if len(samples) < RATE:
        raise UserError("The song is shorter than a second. Fix: choose another song.")
    beats, downbeats = Audio2Beats(str(beat_model()))(samples, RATE)
    if not len(beats) or not len(downbeats):
        raise NoBeats(
            "No beats were found. Fix: choose another song. Speech goes over a song as "
            "a sound: pmag sounds extract <kept song> --from-song, or pmag sounds add "
            "<file>"
        )
    return [round(float(b), 3) for b in beats], [round(float(d), 3) for d in downbeats]


def shift(beats: list[float], downbeats: list[float], offset: int) -> list[float]:
    places = sorted(
        {
            min(range(len(beats)), key=lambda place: abs(beats[place] - downbeat))
            for downbeat in downbeats  # Not always exactly on a beat.
        }
    )
    first, last = (
        (places[1] - places[0], places[-1] - places[-2]) if places[1:] else (4, 4)
    )
    places = [
        *range(places[0] - first, -offset - 1, -first)[::-1],
        *places,
        *range(places[-1] + last, len(beats) - offset, last),
    ]
    return [beats[p + offset] for p in places if 0 <= p + offset < len(beats)]


def measure(samples: Samples, beats: list[float], downbeats: list[float]) -> Song:
    duration = len(samples) / RATE
    short = min((b - a for a, b in pairwise(beats)), default=0) / 2
    inner = [d for d in downbeats if short < d < duration - short]
    edges = [0, *inner, round(duration, 3)]
    energies = [
        float(np.sqrt(np.mean(samples[int(a * RATE) : math.ceil(b * RATE)] ** 2)))
        for a, b in pairwise(edges)
    ]
    bars = [
        Bar(
            start=start,
            end=end,
            energy=round(energy, 4),
            band=_band(energy, energies),
        )
        for (start, end), energy in zip(pairwise(edges), energies, strict=True)
    ]
    return Song(
        duration=round(duration, 3), beats=beats, downbeats=downbeats, bars=bars
    )


def _band(energy: float, energies: list[float]) -> Band:
    quieter = sum(other < energy for other in energies)
    equal = energies.count(energy)
    rank = (quieter + equal / 2) / len(energies)
    return "low" if rank < 1 / 3 else "high" if rank > 2 / 3 else "mid"


def waveform(samples: Samples) -> Waveform:
    size = RATE // PEAKS_PER_SECOND
    # The conversion to this rate can go slightly over 1.
    padded = np.pad(np.abs(samples).clip(max=1), (0, -len(samples) % size))
    peaks = padded.reshape(-1, size).max(axis=1)
    return Waveform(
        peaks_per_second=PEAKS_PER_SECOND, peaks=[round(float(p), 3) for p in peaks]
    )
