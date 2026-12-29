import math
from collections.abc import Callable, Mapping, Sequence
from itertools import groupby, pairwise
from pathlib import Path
from statistics import median
from typing import Any, NamedTuple

import numpy as np

from pocketmagpie import tools
from pocketmagpie.song import mean_power
from pocketmagpie.song_join import percent_change, refuse_far_tempo, stretch_to
from pocketmagpie.song_match import NOTES, Span, beat_notes, on_one_beat_length, within
from pocketmagpie.song_stems import (
    NEEDS_PROJECT,
    SPLIT_RATE,
    SongAndVoice,
    SongSound,
    cache_place,
    refuse_one_song,
    spleeter_voices,
)
from pocketmagpie.state import (
    Folder,
    HealthSettings,
    Seconds,
    State,
    UserError,
    refuse_own_link,
    short_fingerprint,
)

# Range and weighting of the notes, measured on split songs: with those of `songs match`
# the liked key and the others lay too close together (0.61 against 0.65).
LOWEST_NOTE_HZ = 60
HIGHEST_NOTE_HZ = 1600
SPECTRUM_POWER = 0.8
NOTE_RULES_VERSION = 2
GAP_WINDOW_SECONDS = 0.05
GAP_UNDER_SUNG_DB = 20
SHORTEST_GAP_SECONDS = 0.2
MOST_LEAD_BEATS = 2
LEAST_PAUSE_LEFT_SECONDS = 0.1
HALVES = 2
# In both test songs sung bars were 0 to 9 dB under the song, and a bar without a voice 44.
MOST_DECIBELS_UNDER = 20
LEAST_SUNG_BARS_SHARE = 0.7
JUMP_PRICE = 0.35
BARS_BETWEEN_JUMPS = 2
MOST_BAR_OFF_SHARE = 0.1
NEVER = -1000.0
BEAT_EDGE_SECONDS = 0.05


class OverSong(NamedTuple):
    name: str
    sound: SongSound
    beats: list[Seconds]
    downbeats: list[Seconds]


class Bars(NamedTuple):
    edges: list[Span]
    usual: np.ndarray
    beats_in_bar: int


class SongNotes(State):
    music: list[list[float]]
    voice: list[list[float]]
    voice_under_song_db: list[float]
    voice_gaps: list[Span]


class Road(NamedTuple):
    fit: float
    worst_bar: float
    band_bars: list[int]


class Found(NamedTuple):
    road: Road
    voice_bar: int
    semitones: int
    sung: float


def _without_extra_downbeats(downbeats: Sequence[Seconds]) -> list[Seconds]:
    # The beat model can hear a downbeat twice a bar for a stretch of a song.
    usual = median(np.diff(downbeats).tolist())
    kept = [downbeats[0]]
    for downbeat, after in pairwise(downbeats[1:]):
        is_short = downbeat - kept[-1] < (1 - MOST_BAR_OFF_SHARE) * usual
        if not (is_short and after - kept[-1] <= (1 + MOST_BAR_OFF_SHARE) * usual):
            kept.append(downbeat)
    return [*kept, downbeats[-1]]


def _bars(beats: Sequence[Seconds], downbeats: Sequence[Seconds], halved: bool) -> Bars:
    starts = _without_extra_downbeats(downbeats)
    if halved:
        starts = sorted([*starts, *((a + b) / 2 for a, b in pairwise(starts))])
    edges = list(pairwise(starts))
    if not edges:
        return Bars([], np.zeros(0, bool), 0)
    lengths = np.array([end - start for start, end in edges])
    usual = np.abs(lengths - np.median(lengths)) <= MOST_BAR_OFF_SHARE * np.median(
        lengths
    )
    counts = [
        sum(
            start - BEAT_EDGE_SECONDS <= beat < end - BEAT_EDGE_SECONDS
            for beat in beats
        )
        for start, end in edges
    ]
    return Bars(edges, usual, round(median(counts)))


def _notes_of(samples: np.ndarray) -> list[float]:
    if not len(samples):
        return [0.0] * NOTES
    notes = beat_notes(
        samples,
        rate=SPLIT_RATE,
        lowest=LOWEST_NOTE_HZ,
        highest=HIGHEST_NOTE_HZ,
        spectrum_power=SPECTRUM_POWER,
        summed_power=1,
    )
    return [round(float(note), 5) for note in notes]


def _voice_gaps(song: np.ndarray, voice: np.ndarray) -> list[Span]:
    window = round(GAP_WINDOW_SECONDS * SPLIT_RATE)
    fewest_windows = round(SHORTEST_GAP_SECONDS / GAP_WINDOW_SECONDS)
    starts = range(0, len(voice), window)
    powers = np.array([mean_power(voice[n : n + window]) for n in starts])
    song_powers = np.array([mean_power(song[n : n + window]) for n in starts])
    sung = powers[
        (powers > 0) & (powers >= song_powers * 10 ** (-MOST_DECIBELS_UNDER / 10))
    ]
    if not len(sung):
        return []
    silent = powers <= sung.mean() * 10 ** (-GAP_UNDER_SUNG_DB / 10)
    gaps, first = [], 0
    for is_silent, run in groupby(silent):
        after = first + len(list(run))
        if is_silent and after - first >= fewest_windows:
            gaps.append((first * GAP_WINDOW_SECONDS, after * GAP_WINDOW_SECONDS))
        first = after
    return gaps


def song_notes(split: SongAndVoice, bars: Bars) -> SongNotes:
    whole = split.song.mean(axis=1)
    voice = split.voice.mean(axis=1)
    music = whole - voice
    notes = SongNotes(
        music=[],
        voice=[],
        voice_under_song_db=[],
        voice_gaps=_voice_gaps(whole, voice),
    )
    for start, end in bars.edges:
        first, middle, last = (
            round(time * SPLIT_RATE) for time in (start, (start + end) / 2, end)
        )
        for low, high in ((first, middle), (middle, last)):
            notes.music.append(_notes_of(music[low:high]))
            notes.voice.append(_notes_of(voice[low:high]))
        sung, all_of_it = mean_power(voice[first:last]), mean_power(whole[first:last])
        under = 10 * math.log10(all_of_it / sung) if sung and all_of_it else 999
        notes.voice_under_song_db.append(round(under, 2))
    return notes


def _beats_back_to_pause(
    gaps: Sequence[Span], time: Seconds, beat: Seconds
) -> float | None:
    begun = [gap for gap in gaps if gap[0] <= time]
    if not begun:
        return None
    start, end = begun[-1]
    if time + LEAST_PAUSE_LEFT_SECONDS <= end:
        return 0
    if time - end > MOST_LEAD_BEATS * beat:
        return None
    return min(max(time - (start + end) / 2, 0) / beat, MOST_LEAD_BEATS)


def _beats_on_to_pause(
    gaps: Sequence[Span], time: Seconds, beat: Seconds
) -> float | None:
    mirrored = [(-end, -start) for start, end in reversed(gaps)]
    return _beats_back_to_pause(mirrored, -time, beat)


def _kept_notes(place: Path, bars: Bars) -> Path:
    edges = [[round(start, 3), round(end, 3)] for start, end in bars.edges]
    return place / f"notes-{short_fingerprint([edges, NOTE_RULES_VERSION])}.json"


def _read_notes(path: Path) -> SongNotes | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return SongNotes.load(path)
    except UserError:
        return None


def _all_notes(
    folder: Folder | None,
    songs: Mapping[str, SongSound],
    bars: Mapping[str, Bars],
    limits: HealthSettings,
    run: Callable[..., None],
) -> dict[str, SongNotes]:
    if folder is None:
        raise UserError(NEEDS_PROJECT)
    files = {
        name: _kept_notes(cache_place(folder, song.sound_hash, "spleeter"), bars[name])
        for name, song in songs.items()
    }
    kept = {name: notes for name, path in files.items() if (notes := _read_notes(path))}
    if len(kept) == len(songs):
        return kept
    made = {
        name: song_notes(split, bars[name])
        for name, split in spleeter_voices(songs, limits, run).items()
    }
    for name, notes in made.items():
        refuse_own_link(files[name])
        files[name].parent.mkdir(parents=True, exist_ok=True)
        notes.save(files[name])
    return made


def bar_fits(voice: SongNotes, band: SongNotes, semitones: int) -> np.ndarray:
    moved = np.roll(np.array(band.music).reshape(-1, NOTES), semitones, axis=1)
    halves = (
        np.array(voice.music).reshape(-1, NOTES) @ moved.T
        + np.array(voice.voice).reshape(-1, NOTES) @ moved.T
    )
    shape = (len(voice.music) // HALVES, HALVES, len(band.music) // HALVES, HALVES)
    by_bar = halves.reshape(shape)
    return np.asarray(
        (by_bar[:, 0, :, 0] + by_bar[:, 1, :, 1]) / HALVES, dtype=np.float64
    )


def best_road_through_band(fits: np.ndarray) -> Road:
    length, count = fits.shape
    total = fits[0].copy()
    back = []
    for row in range(1, length):
        best = np.full(count, NEVER * length)
        came_from = np.zeros(count, int)
        jump_from = int(np.argmax(total))
        for bar in range(count):
            ways = [(total[bar - 1], bar - 1)] if bar else []
            if row % BARS_BETWEEN_JUMPS == 0:
                ways.append((total[jump_from] - JUMP_PRICE, jump_from))
            if ways:
                value, came_from[bar] = max(ways)
                best[bar] = value + fits[row, bar]
        total = best
        back.append(came_from)
    bar = int(np.argmax(total))
    road, score = [bar], float(total[bar])
    for came_from in back[::-1]:
        road.append(int(came_from[road[-1]]))
    road.reverse()
    worst = min(float(fits[row, bar]) for row, bar in enumerate(road))
    return Road(score / length, worst, road)


def _found_places(
    notes: tuple[SongNotes, SongNotes],
    bars: tuple[Bars, Bars],
    spans: tuple[Span | None, Span | None],
    length: int,
    semitones: Sequence[int],
    voice_beat: Seconds,
) -> list[Found]:
    (voice_notes, band_notes), voice = notes, bars[0]
    usable = [
        song.usual
        & within(np.array([start for start, _ in song.edges]), span)
        & within(np.array([end for _, end in song.edges]), span)
        for song, span in zip(bars, spans, strict=True)
    ]
    sung = np.array(voice_notes.voice_under_song_db) <= MOST_DECIBELS_UNDER
    starts = [
        first
        for first in range(len(voice.edges) - length + 1)
        if usable[0][first : first + length].all()
        and sung[first : first + length].mean() >= LEAST_SUNG_BARS_SHARE
        and _beats_back_to_pause(
            voice_notes.voice_gaps, voice.edges[first][0], voice_beat
        )
        is not None
    ]
    if not starts or not usable[1].any():
        return []
    found = []
    for shift in semitones:
        fits = bar_fits(voice_notes, band_notes, shift)
        fits[:, ~usable[1]] = NEVER
        for first in starts:
            road = best_road_through_band(fits[first : first + length])
            if road.worst_bar > NEVER:
                share = float(sung[first : first + length].mean())
                found.append(Found(road, first, shift, share))
    return sorted(found, key=lambda place: -place.road.fit)


def _apart(places: list[Found], length: int, most: int) -> list[Found]:
    kept: list[Found] = []
    for place in places:
        if len(kept) == most:
            break
        if not any(
            other.semitones == place.semitones
            and abs(other.voice_bar - place.voice_bar) < length // 2
            for other in kept
        ):
            kept.append(place)
    return kept


def _band_entries(
    road: list[int], band: Bars, beats_per_bar: float
) -> list[dict[str, Any]]:
    firsts = [0, *(n for n in range(1, len(road)) if road[n] != road[n - 1] + 1)]
    return [
        {
            "at_beat": round(first * beats_per_bar),
            "start": round(band.edges[road[first]][0], 2),
            "end": round(band.edges[road[after - 1]][1], 2),
        }
        for first, after in pairwise([*firsts, len(road)])
    ]


def _place(
    found: Found,
    voice: Bars,
    band: Bars,
    beats_per_bar: float,
    gaps: Sequence[Span],
    beat: Seconds,
) -> dict[str, Any]:
    last = found.voice_bar + len(found.road.band_bars) - 1
    start, end = voice.edges[found.voice_bar][0], voice.edges[last][1]
    lead_in = _beats_back_to_pause(gaps, start, beat)
    assert lead_in is not None
    tail = _beats_on_to_pause(gaps, end, beat)
    return {
        "start": round(start, 2),
        "end": round(end, 2),
        "beats": round(len(found.road.band_bars) * beats_per_bar),
        "voice_in": round(start - lead_in * beat, 2),
        "lead_in": round(lead_in, 2),
        "voice_out": None if tail is None else round(end + tail * beat, 2),
        "tail": None if tail is None else round(tail, 2),
        "semitones": found.semitones,
        "fit": round(found.road.fit, 2),
        "worst_bar": round(found.road.worst_bar, 2),
        "sung": round(found.sung, 2),
        "band": _band_entries(found.road.band_bars, band, beats_per_bar),
    }


def _why_not(
    voice: str, found: list[Found], bars: tuple[Bars, Bars], length: int, least: float
) -> str:
    if bars[0].beats_in_bar != bars[1].beats_in_bar:
        return (
            "The songs have different numbers of beats in a bar. Blend the whole songs "
            "instead"
        )
    if not found:
        return (
            f"No {length} bars in a row of {voice} start by a pause of its voice and "
            f"have the voice in {LEAST_SUNG_BARS_SHARE:.0%} of them, beside usable bars "
            "of the other song. Blend the whole songs instead"
        )
    return (
        f"The best place reaches {found[0].road.fit:.2f}, under {least:g}. Blend the "
        "whole songs instead"
    )


def find_places(
    folder: Folder | None,
    voice: OverSong,
    band: OverSong,
    *,
    bars: int,
    semitones: int | None,
    voice_span: Span | None,
    band_span: Span | None,
    most: int,
    least_fit: float,
    limits: HealthSettings,
    run: Callable[..., None] = tools.run_program,
) -> dict[str, Any]:
    songs = {voice.name: voice.sound, band.name: band.sound}
    refuse_one_song(songs)
    voice_beat, band_beat = (
        median(np.diff(song.beats).tolist()) for song in (voice, band)
    )
    refuse_far_tempo(voice.name, voice_beat, band.name, band_beat)
    voice_beats, band_beats = on_one_beat_length(voice.beats, band.beats)
    voice_halved = len(voice_beats) > len(voice.beats)
    both = (
        _bars(voice_beats, voice.downbeats, voice_halved),
        _bars(band_beats, band.downbeats, len(band_beats) > len(band.beats)),
    )
    notes = _all_notes(
        folder, songs, {voice.name: both[0], band.name: both[1]}, limits, run
    )
    found: list[Found] = []
    if both[0].beats_in_bar == both[1].beats_in_bar:
        found = _found_places(
            (notes[voice.name], notes[band.name]),
            both,
            (voice_span, band_span),
            bars,
            range(-NOTES // 2, NOTES // 2) if semitones is None else [semitones],
            voice_beat,
        )
    voice_song_beats_per_bar = both[0].beats_in_bar / (2 if voice_halved else 1)
    good = [place for place in found if place.road.fit >= least_fit]
    return {
        "voice": voice.name,
        "band": band.name,
        "tempo_change": percent_change(stretch_to(voice_beat, band_beat)),
        "bars": bars,
        "fits": bool(good),
        "best_fit": round(found[0].road.fit, 2) if found else None,
        "least_fit": least_fit,
        "why_not": None if good else _why_not(voice.name, found, both, bars, least_fit),
        "places": [
            _place(
                place,
                *both,
                voice_song_beats_per_bar,
                notes[voice.name].voice_gaps,
                voice_beat,
            )
            for place in _apart(good, bars, most)
        ],
    }
