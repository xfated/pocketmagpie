import numpy as np
from numpy.typing import NDArray

from pocketmagpie.song import RATE, Samples
from pocketmagpie.song_match import SILENT_RMS
from pocketmagpie.state import Seconds, State

LEAST_OVERLAP_SECONDS = 2
LEAST_MATCHED_SECONDS = 2
LEAST_WINDOW_SECONDS = 0.5
# Chosen on synthetic songs (tests/test_song_place.py): a second of the same song scored 0.85
# or more under a voice as loud as the music, another song with the same drums at most 0.74,
# and the same song at 1.05 speed under 0.1. Not measured on real reels yet.
LEAST_ALIKE = 0.8


class SongPlace(State):
    at: Seconds
    start: Seconds
    end: Seconds


def same_song(reference: Samples, song: Samples) -> SongPlace | None:
    if min(len(reference), len(song)) < LEAST_OVERLAP_SECONDS * RATE:
        return None
    lag = _best_lag(reference, song)
    first, stop = max(0, -lag), min(len(reference), len(song) - lag)
    matched = [
        window
        for window, alike in _alike_by_second(reference, song, lag, first, stop)
        if alike >= LEAST_ALIKE
    ]
    if len(matched) < LEAST_MATCHED_SECONDS:
        return None
    return SongPlace(
        at=round(lag / RATE, 3),
        start=round(matched[0].start / RATE, 3),
        end=round(matched[-1].stop / RATE, 3),
    )


def _energy_before(samples: Samples) -> NDArray[np.float64]:
    return np.concatenate([[0], np.cumsum(np.square(samples, dtype=np.float64))])


def _best_lag(reference: Samples, song: Samples) -> int:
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
    return int(lags[np.argmax(alike)])


def _alike_by_second(
    reference: Samples, song: Samples, lag: int, first: int, stop: int
) -> list[tuple[range, float]]:
    found = []
    for second in range(0, len(reference), RATE):
        window = range(max(second, first), min(second + RATE, stop))
        if len(window) < LEAST_WINDOW_SECONDS * RATE:
            continue
        ours = reference[window.start : window.stop].astype(np.float64)
        theirs = song[window.start + lag : window.stop + lag].astype(np.float64)
        size = np.linalg.norm(ours) * np.linalg.norm(theirs)
        silent = size <= len(window) * SILENT_RMS**2
        found.append((window, 0.0 if silent else float(ours @ theirs / size)))
    return found
