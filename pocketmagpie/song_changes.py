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
OCTAVES = len(OCTAVE_EDGES_HZ) - 1
RANGE_DB = 50
# Chosen on one real song, Vibe Ace from librosa 0.6.3.
NOTES_DB = 10
FEWEST_BEATS = 4
# Fitted on 130 songs of SongFormBench, whose sections people marked.
OCTAVE_PEAK_WEIGHTS = {4: 1.179, 8: 1.092, 16: 1.806, 32: 0.681}
NOTES_PEAK_WEIGHTS = {8: 0.333, 16: 0.816, 32: 0.625}
DOWNBEAT_WEIGHT = 1.285
REPEAT_START_WEIGHT = 0.352
LEVEL_JUMP_WEIGHT = 0.039
BIAS = -9.755
SURE_PEAK_STEPS = 6
FEWEST_STEPS_A_SIDE = 2
NARROWEST_SURROUNDINGS_STEPS = 4
ON_DOWNBEAT_SECONDS = 0.05
REPEAT_STEPS = 8
REPEAT_NOTES_WEIGHT = 2
REPEAT_SCALE = 5
BEAT_WITHOUT_BEATS_SECONDS = 0.5
LONGEST_BEAT_SECONDS = 2
GAP_BEATS = 2
SHORTEST_NO_BEATS_SECONDS = 4


class Change(State):
    at: Seconds
    sure: float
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


def _gaps(beats: Sequence[Seconds], end: Seconds) -> list[tuple[Seconds, Seconds]]:
    longest = GAP_BEATS * beat_length(beats)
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
    samples: Samples,
    beats: Sequence[Seconds],
    downbeats: Sequence[Seconds],
    reach: int,
    least_sure: float,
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
    sure = _sureness(decibels, notes, steps, downbeats)[places]
    differences, notes_apart = _sides_apart(decibels, notes, places, reach)
    strength = _octave_distance(differences) + NOTES_DB * notes_apart
    level, low, mid, high = differences[:, OCTAVES:].T
    return [
        Change(
            at=steps[places[index]],
            sure=round(float(sure[index]), 3),
            strength=round(float(strength[index]), 1),
            level=round(float(level[index]), 1),
            low=round(float(low[index]), 1),
            mid=round(float(mid[index]), 1),
            high=round(float(high[index]), 1),
            notes=round(float(notes_apart[index]), 3),
        )
        for index in _peaks(sure, SURE_PEAK_STEPS, least_sure)
    ]


def _sureness(
    decibels: NDArray[np.float64],
    notes: NDArray[np.float64],
    steps: Sequence[Seconds],
    downbeats: Sequence[Seconds],
) -> NDArray[np.float64]:
    score = BIAS + DOWNBEAT_WEIGHT * _on_downbeats(steps, downbeats)
    for reach in OCTAVE_PEAK_WEIGHTS.keys() | NOTES_PEAK_WEIGHTS.keys():
        octaves_apart, notes_apart = _apart_at_every_step(decibels, notes, reach)
        octave_peaks = _against_surroundings(octaves_apart, reach)
        score += OCTAVE_PEAK_WEIGHTS.get(reach, 0) * octave_peaks
        notes_peaks = _against_surroundings(notes_apart, reach)
        score += NOTES_PEAK_WEIGHTS.get(reach, 0) * notes_peaks
    score += REPEAT_START_WEIGHT * _repeats_starting_at_each_step(
        decibels[:, :OCTAVES], notes
    )
    score += LEVEL_JUMP_WEIGHT * _level_jumps(decibels[:, OCTAVES])
    return np.asarray(1 / (1 + np.exp(-score)))


def _sides_apart(
    decibels: NDArray[np.float64],
    notes: NDArray[np.float64],
    places: NDArray[np.int_],
    reach: int,
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    before, after = _sides(decibels, places, reach)
    return after - before, _cosine_distance(notes, places, reach)


def _octave_distance(differences: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.asarray(np.sqrt((differences[:, :OCTAVES] ** 2).mean(axis=1)))


def _apart_at_every_step(
    decibels: NDArray[np.float64], notes: NDArray[np.float64], reach: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    count = len(decibels)
    places = np.arange(FEWEST_STEPS_A_SIDE, count - FEWEST_STEPS_A_SIDE + 1)
    differences, notes_apart = _sides_apart(decibels, notes, places, reach)
    octaves_everywhere, notes_everywhere = np.zeros((2, count + 1))
    octaves_everywhere[places] = _octave_distance(differences)
    notes_everywhere[places] = notes_apart
    return octaves_everywhere, notes_everywhere


def _against_surroundings(
    values: NDArray[np.float64], reach: int
) -> NDArray[np.float64]:
    width = max(reach // 2, NARROWEST_SURROUNDINGS_STEPS)
    highest = [
        values[max(0, place - width) : place + width + 1].max()
        for place in range(len(values))
    ]
    return np.asarray(values / (np.array(highest) + 1e-9))


def _on_downbeats(
    steps: Sequence[Seconds], downbeats: Sequence[Seconds]
) -> NDArray[np.float64]:
    apart = np.abs(np.subtract.outer(np.asarray(steps), np.asarray(downbeats)))
    nearest = apart.min(axis=1, initial=np.inf)
    return np.asarray(nearest < ON_DOWNBEAT_SECONDS, dtype=np.float64)


def _level_jumps(level: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.abs(np.diff(np.concatenate([level[:1], level, level[-1:]])))


def _step_sounds(
    octaves: NDArray[np.float64], notes: NDArray[np.float64]
) -> NDArray[np.float64]:
    loudness = (octaves - octaves.mean(axis=0)) / (octaves.std(axis=0) + 1)
    sizes = np.linalg.norm(notes, axis=1, keepdims=True)
    pitches = notes / (sizes + 1e-6) * REPEAT_NOTES_WEIGHT
    both = np.concatenate([loudness, pitches], axis=1)
    return np.asarray(both / (np.linalg.norm(both, axis=1, keepdims=True) + 1e-9))


def _run_likeness(likeness: NDArray[np.float64], length: int) -> NDArray[np.float64]:
    totals = np.zeros((len(likeness) + 1, len(likeness) + 1))
    for row, values in enumerate(likeness):
        totals[row + 1, 1:] = totals[row, :-1] + values
    return np.asarray((totals[length:, length:] - totals[:-length, :-length]) / length)


def _repeats_starting_at_each_step(
    octaves: NDArray[np.float64], notes: NDArray[np.float64]
) -> NDArray[np.float64]:
    found = np.zeros(len(octaves) + 1)
    if len(octaves) < 2 * REPEAT_STEPS:
        return found
    sounds = _step_sounds(octaves, notes)
    runs = _run_likeness(sounds @ sounds.T, REPEAT_STEPS)
    gained = runs[REPEAT_STEPS:, REPEAT_STEPS:] - runs[:-REPEAT_STEPS, :-REPEAT_STEPS]
    places = np.arange(len(gained))
    far = np.abs(np.subtract.outer(places, places)) >= REPEAT_STEPS
    best = np.where(far, gained, -np.inf).max(axis=1)
    found[REPEAT_STEPS + places] = np.where(far.any(axis=1), best, 0)
    return found * REPEAT_SCALE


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
    loudest = power[:, :OCTAVES].max()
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
    song = load_song(folder)
    beats, downbeats = song.beats, song.downbeats
    settings = folder_settings(folder).song_changes
    reach, least_sure = settings.reach, settings.least_sure
    key = short_fingerprint(
        [file_hash(path), beats, downbeats, reach, least_sure, "changes4"]
    )
    kept = folder.state / "cache/changes" / f"{key}.json"
    if kept.exists():
        return Changes.load(kept).changes
    changes = find_changes(decode_song(path), beats, downbeats, reach, least_sure)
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
