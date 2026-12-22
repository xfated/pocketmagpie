from collections.abc import Sequence
from typing import NamedTuple

import numpy as np

from pocketmagpie.song import RATE, Samples
from pocketmagpie.state import Seconds

LOWEST_NOTE_HZ = 55
HIGHEST_NOTE_HZ = 2000
C0_HZ = 16.3516
NOTES = 12
SILENT_RMS = 1e-4
# Placeholder, not checked on real songs.
LEVEL_COST = 0.02

Span = tuple[Seconds, Seconds]


class Heard(NamedTuple):
    beats: list[Seconds]
    notes: np.ndarray
    power: np.ndarray
    downbeats: np.ndarray


class Place(NamedTuple):
    leave: Seconds
    enter: Seconds
    alike: float
    level_db: float


def beat_notes(part: Samples) -> np.ndarray:
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part))))
    pitches = np.fft.rfftfreq(len(part), 1 / RATE)
    used = (pitches >= LOWEST_NOTE_HZ) & (pitches <= HIGHEST_NOTE_HZ)
    classes = np.round(NOTES * np.log2(pitches[used] / C0_HZ)).astype(int) % NOTES
    found = np.sqrt(np.bincount(classes, weights=spectrum[used], minlength=NOTES))
    found -= found.mean()
    size = np.linalg.norm(found)
    return np.asarray(found / size if size > 0 else np.zeros(NOTES))


def hear(
    samples: Samples, beats: Sequence[Seconds], downbeats: Sequence[Seconds]
) -> Heard:
    places = [round(beat * RATE) for beat in beats]
    notes = np.zeros((max(len(beats) - 1, 0), NOTES), np.float32)
    power = np.zeros(len(notes))
    for number in range(len(notes)):
        part = samples[places[number] : places[number + 1]]
        if not len(part):
            continue
        power[number] = np.mean(np.square(part, dtype=np.float64))
        if power[number] > SILENT_RMS**2:
            notes[number] = beat_notes(part)
    nearest = sorted(
        {int(np.argmin(np.abs(np.asarray(beats) - downbeat))) for downbeat in downbeats}
    )
    return Heard(list(beats), notes, power, np.array(nearest, int))


def around(notes: np.ndarray, places: np.ndarray, reach: int) -> tuple[np.ndarray, ...]:
    numbers = places[:, None] + np.arange(-reach, reach)
    there = (numbers >= 0) & (numbers < len(notes))
    padded = np.concatenate([notes, np.zeros((1, NOTES), np.float32)])
    stacked = padded[np.where(there, numbers, len(notes))]
    return stacked.reshape(len(places), 2 * reach * NOTES), there.astype(np.float32)


def side_power(
    power: np.ndarray, places: np.ndarray, reach: int, *, after: bool
) -> tuple[np.ndarray, np.ndarray]:
    totals = np.concatenate([[0], np.cumsum(power)])
    low = places if after else places - reach
    low, high = np.clip(low, 0, len(power)), np.clip(low + reach, 0, len(power))
    count = high - low
    return (totals[high] - totals[low]) / np.maximum(count, 1), count > 0


def decibels(power: np.ndarray) -> np.ndarray:
    return np.asarray(10 * np.log10(np.maximum(power, SILENT_RMS**2)))


def within(times: np.ndarray, span: Span | None) -> np.ndarray:
    if span is None:
        return np.ones(len(times), bool)
    return (times >= span[0]) & (times <= span[1])


def best_places(
    song: Heard,
    other: Heard,
    *,
    reach: int,
    semitones: int,
    same_song: bool,
    other_gain_db: float,
    leave: Span | None,
    enter: Span | None,
    most: int,
) -> list[Place]:
    leaves, enters = song.downbeats, other.downbeats
    leave_times = np.asarray(song.beats)[leaves]
    enter_times = np.asarray(other.beats)[enters]
    stacked, there = around(song.notes, leaves, reach)
    moved = np.roll(other.notes, semitones, axis=1)
    other_stacked, other_there = around(moved, enters, reach)
    pairs = there @ other_there.T
    alike = (stacked @ other_stacked.T) / np.maximum(pairs, 1)
    before, has_before = side_power(song.power, leaves, reach, after=False)
    following, has_after = side_power(other.power, enters, reach, after=True)
    level = decibels(following)[None, :] + other_gain_db - decibels(before)[:, None]
    jumps = enters[None, :] - leaves[:, None]
    allowed = (
        (pairs >= reach)
        & (has_before & within(leave_times, leave))[:, None]
        & (has_after & within(enter_times, enter))[None, :]
    )
    if same_song:
        allowed &= np.abs(jumps) >= reach
    score = np.where(allowed, alike - LEVEL_COST * np.abs(level), -np.inf)
    found: dict[int, Place] = {}
    for flat in np.argsort(score, axis=None, kind="stable")[::-1]:
        row, column = np.unravel_index(flat, score.shape)
        if len(found) == most or not allowed[row, column]:
            break
        found.setdefault(
            int(jumps[row, column]),
            Place(
                float(leave_times[row]),
                float(enter_times[column]),
                round(float(np.clip(alike[row, column], -1, 1)), 3),
                round(float(level[row, column]), 1),
            ),
        )
    return list(found.values())


def key_between(song: Heard, other: Heard) -> tuple[int, float]:
    wanted, summed = song.notes.sum(axis=0), other.notes.sum(axis=0)
    size = float(np.linalg.norm(wanted) * np.linalg.norm(summed))
    if not size:
        return 0, 0.0
    alike = {
        shift: float(wanted @ np.roll(summed, shift)) / size
        for shift in range(-NOTES // 2, NOTES // 2)
    }
    best = max(alike, key=alike.__getitem__)
    return best, round(alike[best], 3)
