import math
from statistics import median

import numpy as np
from numpy.typing import NDArray

from pocketmagpie.presets import presets
from pocketmagpie.project import SongSettings, project_settings
from pocketmagpie.song import (
    RATE,
    Band,
    Beats,
    beat_name,
    decode_song,
    load_song,
    song_path,
)
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    file_hash,
    folder_settings,
    short_fingerprint,
)

ONSET_HOP = 512
ONSET_CHUNK_FRAMES = 2048
ONSET_WINDOW = 2048
ONSET_GAP = 0.1
ONSET_JUMP_DB = 6
ONSET_FLOOR_DB = -60
ONSET_QUIET_DB = -75
ONSET_SMOOTH = 3
ONSET_START_SHARE = 0.2
ONSET_BED_SAMPLES = round(0.05 * RATE)
ONSET_ENVELOPE_SAMPLES = round(0.003 * RATE)
ONSET_BAND_MARGIN = 4096
ONSET_PEAK_HOPS = 4
# numpy's FFT of a whole song took 10 s and 1 GB when its length had a large prime factor.
FAST_BLOCK_SAMPLES = 65536
# Chosen on made songs: in its own band a single dry drum or piano note is mostly no louder a
# moment after it starts, but claps of several bursts are up to 3.9 dB louder; the middle sung
# note is 2 dB louder.
HIT_MOST_GROWTH_DB = 1
HIT_START_SECONDS = 0.04
HIT_LATER_STARTS = (0.04, 0.06, 0.08)
HIT_LATER_SECONDS = 0.02
# Measured on made snares, hats and pianos on a sung note: the onset's strongest band is often
# the voice's, so a jump in any band counts. 6, 10 and 15 dB kept nearly the same hits.
HIT_BAND_JUMP_DB = 10
# Measured on made songs, against the sound above the bass: a sung note's faint overtones
# above 4 kHz start like a drum, and this limit drops most of those. Against the whole sound
# it also dropped soft hats over a loud bass.
HIT_BAND_MOST_BELOW_DB = 20
BAND_JUMP_AFTER_SECONDS = 0.02
# Measured on made patterns: a longer window hears the last hit of fast 16ths still ringing.
BAND_JUMP_BEFORE_SECONDS = 0.04
# Measured on made claps of several bursts and doubled drums: outside the middle band, where
# quickly sung notes do the same, their first 10 ms mostly come within 4 dB of the loudest
# point of their first 100 ms.
HIT_ATTACK_SECONDS = 0.01
HIT_BODY_SECONDS = 0.1
HIT_MOST_BELOW_PEAK_DB = 4
# Chosen on made songs: a bass drum fading in over 30 ms out of silence grows like a sung
# note but lifts the whole sound far more than 15 dB, and no made sung note lifts it 11 dB.
HIT_CLEAR_JUMP_DB = 15
JUMP_AFTER_SECONDS = 0.05
JUMP_BEFORE_SECONDS = 0.115
# Measured on made snares: an onset in the low band can be found 14 ms after the strike.
JUMP_MARGIN_SECONDS = 0.02

BANDS: dict[Band, tuple[float, float]] = {
    "low": (0, 250),
    "mid": (250, 4000),
    "high": (4000, math.inf),
}


class Onset(State):
    at: Seconds
    band: Band
    rise: Seconds
    strength: float


def band_decibels(samples: NDArray[np.float32]) -> NDArray[np.float64]:
    padded = np.pad(samples, (0, max(0, ONSET_WINDOW - len(samples))))
    windows = np.lib.stride_tricks.sliding_window_view(padded, ONSET_WINDOW)[
        ::ONSET_HOP
    ]
    pitch = np.fft.rfftfreq(ONSET_WINDOW, 1 / RATE)
    in_band = [(pitch >= low) & (pitch < high) for low, high in BANDS.values()]
    chunks = [
        _band_power(windows[first : first + ONSET_CHUNK_FRAMES], in_band)
        for first in range(0, len(windows), ONSET_CHUNK_FRAMES)
    ]
    return 10 * np.log10(np.concatenate(chunks, axis=1) + 1e-12)


def _band_power(
    windows: NDArray[np.float32], in_band: list[NDArray[np.bool_]]
) -> NDArray[np.float64]:
    power = np.abs(np.fft.rfft(windows * np.hanning(ONSET_WINDOW), axis=1)) ** 2
    return np.stack([power[:, band].sum(axis=1) for band in in_band])


def find_onsets(samples: NDArray[np.float32]) -> list[Onset]:
    decibels = band_decibels(samples)
    floor = np.maximum(
        decibels.max(axis=1, keepdims=True) + ONSET_FLOOR_DB,
        decibels.max() + ONSET_QUIET_DB,
    )
    levels = np.maximum(decibels, floor)
    gap = round(ONSET_GAP * RATE / ONSET_HOP)
    candidates = [
        (added, hop, band)
        for band, band_levels in enumerate(levels)
        for added, hop in _flux_peaks(band_levels, gap)
    ]
    kept: list[tuple[float, int, int]] = []
    for added, hop, band in sorted(candidates, reverse=True):
        if all(abs(hop - other_hop) > gap for _, other_hop, _ in kept):
            kept.append((added, hop, band))
    names = list(BANDS)
    return [
        Onset(
            at=round(_sound_start(samples, hop, names[band]) / RATE, 3),
            band=names[band],
            rise=round(_rise(levels[band], hop) * ONSET_HOP / RATE, 3),
            strength=round(10 * math.log10(max(added, 1e-12)), 1),
        )
        for added, hop, band in sorted(kept, key=lambda each: each[1])
    ]


def _added_power(levels: NDArray[np.float64], hop: int) -> float:
    peak = levels[hop : hop + ONSET_PEAK_HOPS].max()
    return float(10 ** (peak / 10) - 10 ** (levels[max(0, hop - 1)] / 10))


def _sound_start(samples: NDArray[np.float32], hop: int, band: Band) -> int:
    first = max(0, (hop - 1) * ONSET_HOP + ONSET_WINDOW // 2)
    bed_first = max(0, first - ONSET_BED_SAMPLES)
    end = min(len(samples), hop * ONSET_HOP + ONSET_WINDOW)
    padded = _zero_filled(
        samples, bed_first - ONSET_BAND_MARGIN, end + ONSET_BAND_MARGIN
    )
    heard = _envelope(_in_band(padded, band))[ONSET_BAND_MARGIN:-ONSET_BAND_MARGIN]
    before, near = heard[: first - bed_first], heard[first - bed_first :]
    if not len(near):
        return first
    bed = float(before.max()) if len(before) else 0.0
    if bed >= near.max():
        return hop * ONSET_HOP + ONSET_WINDOW // 2
    return first + int(np.argmax(near >= bed + ONSET_START_SHARE * (near.max() - bed)))


def _zero_filled(
    samples: NDArray[np.float32], start: int, stop: int
) -> NDArray[np.float32]:
    inside = samples[max(0, start) : min(len(samples), stop)]
    return np.pad(inside, (max(0, -start), max(0, stop - len(samples))))


def _in_band(samples: NDArray[np.float32], band: Band) -> NDArray[np.float32]:
    low, high = BANDS[band]
    spectrum = np.fft.rfft(samples)
    pitch = np.fft.rfftfreq(len(samples), 1 / RATE)
    spectrum[(pitch < low) | (pitch >= high)] = 0
    return np.fft.irfft(spectrum, len(samples)).astype(np.float32)


def _envelope(samples: NDArray[np.float32]) -> NDArray[np.float64]:
    window = np.ones(ONSET_ENVELOPE_SAMPLES)
    return np.convolve(np.abs(samples), window, mode="same")


def _flux_peaks(levels: NDArray[np.float64], gap: int) -> list[tuple[float, int]]:
    flux = np.maximum(np.diff(levels, prepend=levels[0]), 0)
    hops = np.flatnonzero(flux > ONSET_JUMP_DB)
    added = [_added_power(levels, int(hop)) for hop in hops]
    lows = np.searchsorted(hops, hops - gap)
    highs = np.searchsorted(hops, hops + gap, "right")
    return [
        (power, int(hop))
        for hop, power, low, high in zip(hops, added, lows, highs, strict=True)
        if power >= max(added[low:high])
    ]


def _rise(levels: NDArray[np.float64], hop: int) -> int:
    smooth = np.convolve(levels, np.ones(ONSET_SMOOTH), mode="same")
    steps = 0
    while (
        hop + steps + 1 < len(smooth) and smooth[hop + steps + 1] > smooth[hop + steps]
    ):
        steps += 1
    return steps


class Hits(State):
    hits: list[Onset]


def loud_hits(samples: NDArray[np.float32], least_db: float) -> list[Onset]:
    onsets = find_onsets(samples)
    least = median(each.strength for each in onsets) + least_db if onsets else 0
    return _struck(samples, [each for each in onsets if each.strength >= least])


def _struck(samples: NDArray[np.float32], onsets: list[Onset]) -> list[Onset]:
    if not onsets:
        return []
    bands = {band: _song_in_band(samples, band) for band in BANDS}
    above_bass = samples - bands["low"]
    return [
        each
        for each in onsets
        if any(
            _is_struck(heard, band, each.at) and _is_audible(heard, above_bass, each.at)
            for band, heard in bands.items()
        )
        or _jump_db(samples, each.at, JUMP_AFTER_SECONDS, JUMP_BEFORE_SECONDS)
        >= HIT_CLEAR_JUMP_DB
    ]


def _song_in_band(samples: NDArray[np.float32], band: Band) -> NDArray[np.float32]:
    blocks = math.ceil((len(samples) + ONSET_BAND_MARGIN) / FAST_BLOCK_SAMPLES)
    padded = _zero_filled(samples, 0, blocks * FAST_BLOCK_SAMPLES)
    return _in_band(padded, band)[: len(samples)]


def _is_audible(
    heard: NDArray[np.float32], above_bass: NDArray[np.float32], at: Seconds
) -> bool:
    end = at + BAND_JUMP_AFTER_SECONDS
    below = _level_db(above_bass, at, end) - _level_db(heard, at, end)
    return below <= HIT_BAND_MOST_BELOW_DB


def _is_struck(heard: NDArray[np.float32], band: Band, at: Seconds) -> bool:
    jump = _jump_db(heard, at, BAND_JUMP_AFTER_SECONDS, BAND_JUMP_BEFORE_SECONDS)
    return jump >= HIT_BAND_JUMP_DB and (
        _growth_db(heard, at) <= HIT_MOST_GROWTH_DB
        or (band != "mid" and _peaks_at_once(heard, at))
    )


def _peaks_at_once(heard: NDArray[np.float32], at: Seconds) -> bool:
    body = _envelope(_between(heard, at, at + HIT_BODY_SECONDS))
    attack = body[: round(HIT_ATTACK_SECONDS * RATE)]
    return bool(attack.max() >= body.max() * 10 ** (-HIT_MOST_BELOW_PEAK_DB / 20))


def _growth_db(samples: NDArray[np.float32], at: Seconds) -> float:
    later = max(
        _level_db(samples, at + start, at + start + HIT_LATER_SECONDS)
        for start in HIT_LATER_STARTS
    )
    return later - _level_db(samples, at, at + HIT_START_SECONDS)


def _jump_db(
    samples: NDArray[np.float32], at: Seconds, after: Seconds, before: Seconds
) -> float:
    quiet = _level_db(samples, at - before, at - JUMP_MARGIN_SECONDS)
    return _level_db(samples, at, at + after) - quiet


def _between(
    samples: NDArray[np.float32], start: Seconds, end: Seconds
) -> NDArray[np.float32]:
    return samples[max(0, round(start * RATE)) : max(0, round(end * RATE))]


def _level_db(samples: NDArray[np.float32], start: Seconds, end: Seconds) -> float:
    part = _between(samples, start, end)
    power = float(np.mean(part**2)) if len(part) else 0.0
    return 10 * math.log10(power + 1e-9)


def song_hits(folder: Folder) -> list[Onset]:
    path = song_path(folder)
    if not path.exists():
        raise UserError("No song yet. Fix: pmag song <file>")
    least_db = folder_settings(folder).hits.least_db
    key = short_fingerprint([file_hash(path), least_db, "hits2"])
    kept = folder.state / "cache/hits" / f"{key}.json"
    if kept.exists():
        return Hits.load(kept).hits
    hits = loud_hits(decode_song(path), least_db)
    kept.parent.mkdir(parents=True, exist_ok=True)
    Hits(hits=hits).save(kept)
    return hits


def reel_onsets(folder: Folder, settings: SongSettings) -> list[Onset]:
    return [
        each.model_copy(update={"at": round(each.at - settings.reel_start, 3)})
        for each in song_hits(folder)
        if each.at >= settings.start
    ]


class ReelHit(State):
    at: Seconds
    beat: str | None
    band: Band
    strength: float


class ReelHits(State):
    song_start: Seconds
    song_delay: Seconds
    hits: list[ReelHit]


def reel_hits(folder: Folder, start: Seconds, end: Seconds | None) -> ReelHits:
    settings = project_settings(folder).song
    beats = Beats.of(load_song(folder), settings, presets(folder).defaults.fps)
    inside = [
        each
        for each in reel_onsets(folder, settings)
        if each.at >= start and (end is None or each.at <= end)
    ]
    steps = (
        beats.steps_at([each.at for each in inside])
        if beats.times
        else [None] * len(inside)
    )
    return ReelHits(
        song_start=settings.start,
        song_delay=settings.delay,
        hits=[
            ReelHit(
                at=round(each.at, 3),
                beat=None if step is None else beat_name(step),
                band=each.band,
                strength=each.strength,
            )
            for each, step in zip(inside, steps, strict=True)
        ],
    )
