from itertools import pairwise

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.song import RATE, Samples
from pocketmagpie.song_match import SILENT_RMS
from pocketmagpie.state import Seconds, State

LEAST_OVERLAP_SECONDS = 2
LEAST_MATCHED_SECONDS = 2
LEAST_WINDOW_SECONDS = 0.5
# A repeating part of a song matches in several places, and a short overlap can match one
# better than the true place matches the whole. So the best lags, this far apart, are each
# scored by second. Chosen on the synthetic songs, not measured on real reels yet.
LAGS_TRIED = 32
LAGS_APART_SECONDS = 0.1
EQUALLY_ALIKE = 0.02
# Chosen on synthetic songs (tests/test_song_place.py): a second of the same song scored 0.85
# or more under a voice as loud as the music, another song with the same drums at most 0.74,
# and the same song at 1.05 speed under 0.1. Not measured on real reels yet.
LEAST_ALIKE = 0.8


class SongPlace(State):
    at: Seconds
    start: Seconds
    end: Seconds


def same_song(reference: Samples, song: Samples) -> list[SongPlace]:
    if min(len(reference), len(song)) < LEAST_OVERLAP_SECONDS * RATE:
        return []
    tried = [_place(reference, song, lag) for lag in _likely_lags(reference, song)]
    most = max((seconds for _, seconds, _ in tried), default=0)
    if most < LEAST_MATCHED_SECONDS:
        return []
    fullest = [
        (place, alike) for place, seconds, alike in tried if place and seconds == most
    ]
    best = max(alike for _, alike in fullest)
    return [place for place, alike in fullest if alike >= best - EQUALLY_ALIKE]


def nearest_the_reel(
    places: list[SongPlace], reel_start: Seconds, length: Seconds
) -> SongPlace:
    def covered(place: SongPlace) -> tuple[Seconds, Seconds]:
        first = place.at + place.start - reel_start
        last = place.at + place.end - reel_start
        return min(last, length) - max(first, 0), -abs(place.at - reel_start)

    return max(places, key=covered)


def _place(
    reference: Samples, song: Samples, lag: int
) -> tuple[SongPlace | None, int, float]:
    first, stop = max(0, -lag), min(len(reference), len(song) - lag)
    matched = [
        (window, alike)
        for window, alike in _alike_by_second(reference, song, lag, first, stop)
        if alike >= LEAST_ALIKE
    ]
    if not matched:
        return None, 0, 0.0
    place = SongPlace(
        at=round(lag / RATE, 3),
        start=round(matched[0][0].start / RATE, 3),
        end=round(matched[-1][0].stop / RATE, 3),
    )
    return place, len(matched), sum(alike for _, alike in matched) / len(matched)


def _energy_before(samples: Samples) -> NDArray[np.float64]:
    return np.concatenate([[0], np.cumsum(np.square(samples, dtype=np.float64))])


def _likely_lags(reference: Samples, song: Samples) -> list[int]:
    least = LEAST_OVERLAP_SECONDS * RATE
    size = 1 << (len(reference) + len(song)).bit_length()
    spectrum = np.conj(np.fft.rfft(reference, size)) * np.fft.rfft(song, size)
    together = np.fft.irfft(spectrum, size)
    lags = np.arange(least - len(reference), len(song) - least + 1)
    first = np.maximum(0, -lags)
    stop = np.minimum(len(reference), len(song) - lags)
    ours, theirs = _energy_before(reference), _energy_before(song)
    our_energy = ours[stop] - ours[first]
    their_energy = theirs[stop + lags] - theirs[first + lags]
    loud_enough = np.minimum(our_energy, their_energy) > (stop - first) * SILENT_RMS**2
    alike = np.divide(
        together[lags % size],
        np.sqrt(our_energy * their_energy),
        out=np.zeros(len(lags)),
        where=loud_enough,
    )
    apart = round(LAGS_APART_SECONDS * RATE)
    found: list[int] = []
    for _ in range(LAGS_TRIED):
        best = int(np.argmax(alike))
        if alike[best] <= 0:
            break
        found.append(int(lags[best]))
        alike[max(0, best - apart) : best + apart] = 0
    return found


def _seconds(first: int, stop: int) -> list[range]:
    edges = [first, *range((first // RATE + 1) * RATE, stop, RATE), stop]
    least = LEAST_WINDOW_SECONDS * RATE
    if len(edges) > 2 and edges[1] - edges[0] < least:
        del edges[1]
    if len(edges) > 2 and edges[-1] - edges[-2] < least:
        del edges[-2]
    return [range(start, end) for start, end in pairwise(edges)]


def _alike_by_second(
    reference: Samples, song: Samples, lag: int, first: int, stop: int
) -> list[tuple[range, float]]:
    found = []
    for window in _seconds(first, stop):
        ours = reference[window.start : window.stop].astype(np.float64)
        theirs = song[window.start + lag : window.stop + lag].astype(np.float64)
        size = np.linalg.norm(ours) * np.linalg.norm(theirs)
        silent = size <= len(window) * SILENT_RMS**2
        found.append((window, 0.0 if silent else float(ours @ theirs / size)))
    return found
