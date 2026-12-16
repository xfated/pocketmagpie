"""The song of an outing: its beats, its bars and how loud each bar is."""

import json
import math
from itertools import pairwise
from pathlib import Path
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

from pocketmagpie.outings import Outing, outing_folder, outing_settings
from pocketmagpie.state import (
    Folder,
    State,
    Step,
    UserError,
    file_hash,
    locked,
    note_change,
    refuse_links,
)
from pocketmagpie.tools import run_tool

Band = Literal["low", "mid", "high"]
Samples = NDArray[np.float32]

RATE = 22050  # Samples per second that beat_this expects.
PEAKS_PER_SECOND = 50
LONGEST = 60 * 60  # Seconds of a song to use. They are all held in memory.


class Bar(State):
    start: float
    end: float
    energy: float  # Root mean square of the samples.
    band: Band


class Song(State):
    """`beats.json`. Times are in seconds from the start of `audio/song.flac`."""

    duration: float
    beats: list[float]
    downbeats: list[float]
    # From the start of the song to its end, without gaps.
    bars: list[Bar] = Field(min_length=1)


class Waveform(State):
    """`waveform.json`: the loudest sample, from 0 to 1, in each piece of the song."""

    peaks_per_second: int
    peaks: list[float]


class Beats(NamedTuple):
    """What a `Time` needs to be given or written as a beat of the reel."""

    times: list[float]  # Seconds in the reel. The first one is beat 0.
    fps: float

    @classmethod
    def counted(cls, song: Song, start: float) -> list[float]:
        """The beats of the song that count in a reel that starts here."""
        return [b for b in song.beats if b >= start - 0.1 - 1e-9]

    @classmethod
    def of(cls, song: Song, start: float, fps: float) -> "Beats":
        """The beats of a reel that starts here in the song."""
        return cls([max(0, b - start) for b in cls.counted(song, start)], fps)

    def time(self, number: float) -> float:
        if not 0 <= number <= len(self.times) - 1:  # Also when it isn't a number.
            last = len(self.times) - 1
            raise ValueError(
                f"the reel has beats 0b to {last}b"
                if self.times
                else "the reel has no beats"
            )
        whole = int(number)
        after = self.times[min(whole + 1, len(self.times) - 1)]
        return self.times[whole] + (number - whole) * (after - self.times[whole])

    def name(self, time: float) -> str | None:
        """`4b` or `4.5b`, if a beat or the middle of two is on the same frame."""
        for half in range(2 * len(self.times) - 1):
            if round(self.time(half / 2) * self.fps) == round(time * self.fps):
                return f"{half / 2:g}b"
        return None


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


# Seconds in the reel. With `Beats` as context, `"4b"` is read and written too.
Time = Annotated[
    float,
    Field(ge=0, le=86400),
    BeforeValidator(_read_time),
    PlainSerializer(_write_time),
]


def song_path(folder: Folder, outing: Outing) -> Path:
    return outing_folder(folder, outing) / "audio/song.flac"


def load_song(folder: Folder, outing: Outing) -> Song:
    path = outing_folder(folder, outing) / "beats.json"
    if not path.exists():
        raise UserError(f"There is no song. Fix: pmag song {outing.id} <file>")
    return Song.load(path)


def song_step(folder: Folder, outing: Outing) -> Step:
    def inputs() -> dict[str, str]:
        path = song_path(folder, outing)
        offset = outing_settings(folder, outing).song.downbeat_offset
        return {
            "audio/song.flac": file_hash(path) if path.exists() else "missing",
            "song.downbeat_offset": str(offset),
        }

    return Step("song", outing_folder(folder, outing) / "stamps", inputs)


def add_song(folder: Folder, outing: Outing, source: Path) -> None:
    """Copy the sound of an audio file or a video. It stays lossless, without tags."""
    source = source.expanduser().resolve()
    if not source.is_file():
        raise UserError(f"{source} is not a file.")
    show = ["-select_streams", "a", "-of", "json", "-show_entries"]
    show += ["stream=codec_name,channels:stream_disposition=default:format=duration"]
    probed = json.loads(run_tool("ffprobe", *show, source))
    # iPhone videos have a second track that ffmpeg has no decoder or name for.
    tracks = [
        (not track["disposition"]["default"], number, track["channels"])
        for number, track in enumerate(probed["streams"])
        if track.get("codec_name", "unknown") != "unknown"
    ]
    if not tracks:
        raise UserError(f"{source} has no sound that can be used.")
    length = float(probed["format"].get("duration", 0))
    _, number, channels = min(tracks)
    # ffmpeg's own change from mono to stereo makes it quieter.
    stereo = ["-af", "pan=stereo|c0=c0|c1=c0"] if channels == 1 else ["-ac", "2"]
    output = song_path(folder, outing)
    with locked(song_step(folder, outing).lock):
        refuse_links(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        before = file_hash(output) if output.exists() else None
        run_tool(
            *("ffmpeg", "-i", source, "-map", f"0:a:{number}"),
            *(*stereo, "-ar", "48000", "-c:a", "flac"),
            output=output,
            folder=folder.state,
            timeout=60 + length,
        )
        if file_hash(output) != before:
            note_change(output)


def analyse_song(folder: Folder, outing: Outing) -> Song:
    path = song_path(folder, outing)
    if not path.exists():
        raise UserError(f"No song yet. Fix: pmag song {outing.id} <file>")

    def work() -> tuple[Song, list[Path]]:
        raw = run_tool(
            "ffmpeg", "-t", str(LONGEST), "-i", path, "-ar", str(RATE), "-f", "f32le"
        )
        samples = np.frombuffer(raw, np.float32).reshape(-1, 2).mean(axis=1)
        beats, downbeats = find_beats(samples)
        offset = outing_settings(folder, outing).song.downbeat_offset
        song = measure(samples, beats, shift(beats, downbeats, offset))
        made = [
            outing_folder(folder, outing) / n for n in ("beats.json", "waveform.json")
        ]
        song.save(made[0])
        waveform(samples).save(made[1])
        return song, made

    return song_step(folder, outing).run(work)


def find_beats(samples: Samples) -> tuple[list[float], list[float]]:
    """The beats, and the ones that start a bar."""
    # Imported here because loading torch would slow down every other command.
    from beat_this.inference import Audio2Beats

    from pocketmagpie.models import beat_model

    if len(samples) < RATE:
        raise UserError("The song is shorter than a second. Fix: choose another song.")
    beats, downbeats = Audio2Beats(str(beat_model()))(samples, RATE)
    if not len(beats) or not len(downbeats):
        raise UserError("No beats were found in the song. Fix: choose another song.")
    return [round(float(b), 3) for b in beats], [round(float(d), 3) for d in downbeats]


def shift(beats: list[float], downbeats: list[float], offset: int) -> list[float]:
    """Start every bar this many beats later, or earlier if it is negative."""
    places = sorted(
        {
            min(range(len(beats)), key=lambda place: abs(beats[place] - downbeat))
            for downbeat in downbeats  # Not always exactly on a beat.
        }
    )
    # Add the bars that the shift brings into the song at either end.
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
    # Less than half a beat before the first bar or after the last one isn't a bar.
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
    """Which third of the bars it is in. Bars that are equally loud get the same band."""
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
