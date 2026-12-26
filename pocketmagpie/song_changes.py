from collections.abc import Sequence
from itertools import pairwise

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.presets import presets
from pocketmagpie.project import SongSettings, project_settings
from pocketmagpie.song import (
    RATE,
    Beats,
    Samples,
    beat_of,
    decode_song,
    load_song,
    song_path,
)
from pocketmagpie.song_match import SILENT_RMS, hear
from pocketmagpie.sound.onsets import BANDS
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    file_hash,
    folder_settings,
    short_fingerprint,
)

OCTAVE_EDGES_HZ = [40 * 2**octave for octave in range(9)]
RANGE_DB = 50
# Chosen on one real song, Vibe Ace from librosa 0.6.3.
NOTES_DB = 10
FEWEST_BEATS = 4
BEAT_WITHOUT_BEATS_SECONDS = 0.5
LONGEST_BEAT_SECONDS = 2
GAP_BEATS = 2
SHORTEST_NO_BEATS_SECONDS = 4


class Change(State):
    at: Seconds
    strength: float
    level: float
    low: float
    mid: float
    high: float
    notes: float


class Changes(State):
    changes: list[Change]


def beat_length(beats: Sequence[Seconds]) -> Seconds:
    found = beat_of(beats) if len(beats) > 1 else BEAT_WITHOUT_BEATS_SECONDS
    return found if found <= LONGEST_BEAT_SECONDS else BEAT_WITHOUT_BEATS_SECONDS


def longest_beat_gap(beats: Sequence[Seconds]) -> Seconds:
    return GAP_BEATS * beat_length(beats)


def _gaps(beats: Sequence[Seconds], end: Seconds) -> list[tuple[Seconds, Seconds]]:
    longest = longest_beat_gap(beats)
    return [(a, b) for a, b in pairwise([0, *beats, end]) if b - a > longest]


def _steps(beats: Sequence[Seconds], end: Seconds) -> list[Seconds]:
    beat = beat_length(beats)
    found = set(beats)
    for first, last in _gaps(beats, end):
        filled = np.linspace(first, last, round((last - first) / beat) + 1)
        inner = (round(float(step), 3) for step in filled[1:-1])
        found.update([first, *inner, last])
    return sorted(found)


def find_changes(
    samples: Samples, beats: Sequence[Seconds], reach: int, least_db: float
) -> list[Change]:
    steps = _steps(beats, round(len(samples) / RATE, 3))
    count = len(steps) - 1
    if count < 2 * FEWEST_BEATS:
        return []
    parts = [
        samples[round(start * RATE) : round(end * RATE)]
        for start, end in pairwise(steps)
    ]
    decibels = _band_decibels(np.stack([_band_power(part) for part in parts]))
    notes = hear(samples, steps, []).notes.astype(np.float64)
    places = np.arange(FEWEST_BEATS, count - FEWEST_BEATS + 1)
    before, after = _sides(decibels, places, reach)
    differences = after - before
    octaves = differences[:, : len(OCTAVE_EDGES_HZ) - 1]
    notes_apart = _cosine_distance(notes, places, reach)
    strength = np.sqrt((octaves**2).mean(axis=1)) + NOTES_DB * notes_apart
    level, low, mid, high = differences[:, octaves.shape[1] :].T
    return [
        Change(
            at=steps[places[index]],
            strength=round(float(strength[index]), 1),
            level=round(float(level[index]), 1),
            low=round(float(low[index]), 1),
            mid=round(float(mid[index]), 1),
            high=round(float(high[index]), 1),
            notes=round(float(notes_apart[index]), 3),
        )
        for index in _peaks(strength, reach // 2, least_db)
    ]


def _band_power(part: Samples) -> NDArray[np.float64]:
    bands = [*pairwise(OCTAVE_EDGES_HZ), (0, np.inf), *BANDS.values()]
    if not len(part):
        return np.zeros(len(bands))
    window = np.hanning(len(part))
    power = np.abs(np.fft.rfft(part * window)) ** 2
    power *= 2 / max(len(part) * np.sum(window**2), 1)
    pitch = np.fft.rfftfreq(len(part), 1 / RATE)
    return np.array(
        [power[(pitch >= low) & (pitch < high)].sum() for low, high in bands]
    )


def _band_decibels(power: NDArray[np.float64]) -> NDArray[np.float64]:
    loudest = power[:, : len(OCTAVE_EDGES_HZ) - 1].max()
    floor = max(loudest * 10 ** (-RANGE_DB / 10), SILENT_RMS**2)
    return np.asarray(10 * np.log10(np.maximum(power, floor)))


def _means(
    values: NDArray[np.float64], starts: NDArray[np.int_], ends: NDArray[np.int_]
) -> NDArray[np.float64]:
    totals = np.concatenate([np.zeros((1, values.shape[1])), values.cumsum(axis=0)])
    return np.asarray((totals[ends] - totals[starts]) / (ends - starts)[:, None])


def _sides(
    values: NDArray[np.float64], places: NDArray[np.int_], reach: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    before = _means(values, np.maximum(places - reach, 0), places)
    after = _means(values, places, np.minimum(places + reach, len(values)))
    return before, after


def _cosine_distance(
    notes: NDArray[np.float64], places: NDArray[np.int_], reach: int
) -> NDArray[np.float64]:
    before, after = _sides(notes, places, reach)
    sizes = np.linalg.norm(before, axis=1) * np.linalg.norm(after, axis=1)
    silent = sizes < 1e-6
    alike = (before * after).sum(axis=1) / np.where(silent, 1, sizes)
    return np.where(silent, 0, np.clip(1 - alike, 0, 2))


def _peaks(strength: NDArray[np.float64], reach: int, least: float) -> list[int]:
    even = np.round(strength, 6)
    return [
        index
        for index, value in enumerate(even)
        if value >= least
        and (even[max(0, index - reach) : index] < value).all()
        and (even[index + 1 : index + reach + 1] <= value).all()
    ]


def song_changes(folder: Folder) -> list[Change]:
    path = song_path(folder)
    if not path.exists():
        raise UserError("No song yet. Fix: pmag song <file>")
    beats = load_song(folder).beats
    settings = folder_settings(folder).song_changes
    key = short_fingerprint(
        [file_hash(path), beats, settings.reach, settings.least_db, "changes3"]
    )
    kept = folder.state / "cache/changes" / f"{key}.json"
    if kept.exists():
        return Changes.load(kept).changes
    changes = find_changes(decode_song(path), beats, settings.reach, settings.least_db)
    kept.parent.mkdir(parents=True, exist_ok=True)
    Changes(changes=changes).save(kept)
    return changes


class ReelChange(Change):
    reel: Seconds | None
    beat: str | None


class NoBeats(State):
    start: Seconds
    end: Seconds
    reel: Seconds | None


def _reel_time(at: Seconds, settings: SongSettings) -> Seconds | None:
    return round(at - settings.reel_start, 3) if at >= settings.start else None


def reel_changes(folder: Folder) -> list[ReelChange]:
    settings = project_settings(folder).song
    changes = song_changes(folder)
    beats = Beats.of(load_song(folder), settings, presets(folder).defaults.fps)
    found = []
    for change in changes:
        reel = _reel_time(change.at, settings)
        beat = beats.name(reel) if reel is not None and beats.times else None
        found.append(ReelChange(**change.model_dump(), reel=reel, beat=beat))
    return found


def no_beats(folder: Folder) -> list[NoBeats]:
    settings = project_settings(folder).song
    song = load_song(folder)
    return [
        NoBeats(
            start=start,
            end=end,
            reel=_reel_time(max(start, settings.start), settings)
            if end > settings.start
            else None,
        )
        for start, end in _gaps(song.beats, song.duration)
        if end - start >= SHORTEST_NO_BEATS_SECONDS
    ]
