import math
from collections.abc import Sequence
from itertools import combinations, pairwise
from statistics import geometric_mean, median
from typing import Any, NamedTuple

import numpy as np
from pydantic import Field, ValidationError

from pocketmagpie.song import LONGEST_SECONDS
from pocketmagpie.song_join import (
    BEAT_ROUNDING_SECONDS,
    JOIN_RATE,
    MOST_SEMITONES,
    MOST_TEMPO_CHANGE,
    SHORTEST_FADE_SECONDS,
    AskedPart,
    BeatLine,
    JoinedPart,
    Piece,
    SourceSong,
    gain_to,
    line_near,
    percent_change,
    piece_filters,
    piece_of,
    stretch_to,
    too_far,
)
from pocketmagpie.sound.loudness import limiter
from pocketmagpie.state import CheckSettings, Seconds, State, UserError

MOST_LAYERS = 40
LEAST_GAIN_DB = -24
MOST_GAIN_DB = 6
MOST_GRID_BEATS = 100_000
COUNTED_BEATS_AT_A_TIME = 8
MOST_STRAY_BEATS = 0.25
MOST_TEMPO_STEP = 0.1
CHECKED_BEATS = 8
FEWEST_CHECKED_BEATS = 4

Span = tuple[Seconds, Seconds]
TimedWords = list[tuple[Seconds, Seconds, str]]


class MixLayer(State):
    song: str
    start: Seconds = Field(ge=0)
    end: Seconds
    at_beat: int = Field(ge=0, le=MOST_GRID_BEATS)
    lead_in: float = Field(default=0, ge=0)
    tail: float = Field(default=0, ge=0)
    fade_in: float = Field(default=0, ge=0)
    fade_out: float = Field(default=0, ge=0)
    semitones: int = Field(default=0, ge=-MOST_SEMITONES, le=MOST_SEMITONES)
    gain_db: float = Field(default=0, ge=LEAST_GAIN_DB, le=MOST_GAIN_DB)


class MixPlan(State):
    tempo: float | None = Field(default=None, ge=1, le=1000)
    layers: list[MixLayer] = Field(min_length=1, max_length=MOST_LAYERS)


class SnappedLayer(NamedTuple):
    asked: MixLayer
    source: SourceSong
    start: Seconds
    end: Seconds
    beat: Seconds


class PlacedLayer(NamedTuple):
    asked: MixLayer
    piece: Piece
    at: Seconds

    @property
    def begins(self) -> Seconds:
        return self.at - self.piece.run_before

    @property
    def ends(self) -> Seconds:
        return self.begins + self.piece.samples / JOIN_RATE


class Mix(NamedTuple):
    beat: Seconds
    origin: Seconds
    layers: list[PlacedLayer]
    parts: list[JoinedPart]


def read_mix(text: str) -> MixPlan:
    try:
        return MixPlan.model_validate_json(text)
    except ValidationError as error:
        first = error.errors()[0]
        if first["type"] == "json_invalid":
            raise UserError(
                f"The plan is not JSON ({first['msg']}). Fix: give one JSON object with "
                'a "layers" list'
            ) from None
        place = ".".join(map(str, first["loc"])) or "the plan"
        raise UserError(
            f"{place}: {first['msg']}. Fix: see pmag songs mix --help"
        ) from None


def _count_beats(
    name: str,
    source: SourceSong,
    part: Piece,
    entering: BeatLine,
    start: Seconds,
    end: Seconds,
) -> int:
    count, time, period = 0, start, entering.period
    while end - time > 1.5 * COUNTED_BEATS_AT_A_TIME * period:
        expected = time + COUNTED_BEATS_AT_A_TIME * period
        line = line_near(name, source.beats, part.start, part.end, expected)
        ahead = line.nearest(expected, source.length)
        near_period = stretch_to(period, line.period) * period
        is_same_beat = (
            abs(ahead - expected) <= MOST_STRAY_BEATS * period
            and abs(near_period / period - 1) <= MOST_TEMPO_STEP
        )
        time, period = (ahead, near_period) if is_same_beat else (expected, period)
        count += COUNTED_BEATS_AT_A_TIME
    return count + round((end - time) / period)


def _snap(layer: MixLayer, source: SourceSong) -> SnappedLayer:
    name = layer.song
    part = piece_of(AskedPart(name, layer.start, layer.end, layer.semitones), source)
    entering = line_near(name, source.beats, part.start, part.end, part.start)
    leaving = line_near(name, source.beats, part.start, part.end, part.end)
    start = entering.nearest(part.start, source.length)
    end = leaving.nearest(part.end, source.length)
    count = _count_beats(name, source, part, entering, start, end)
    if count < 1:
        raise UserError(
            f"The part {part.start:g}-{part.end:g} s of {name} is under one beat. "
            "Fix: take a longer part"
        )
    return SnappedLayer(layer, source, start, end, (end - start) / count)


def _middle_beat(layers: list[SnappedLayer]) -> Seconds:
    reference = layers[0].beat
    by_song: dict[str, list[float]] = {}
    for layer in layers:
        folded = stretch_to(reference, layer.beat) * reference
        by_song.setdefault(layer.asked.song, []).append(folded)
    return geometric_mean(geometric_mean(beats) for beats in by_song.values())


def _stretch(layer: SnappedLayer, beat: Seconds) -> float:
    stretch = stretch_to(beat, layer.beat)
    if too_far(np.asarray(stretch)):
        raise UserError(
            f"{layer.asked.song} ({60 / layer.beat:.1f} bpm) is more than "
            f"{MOST_TEMPO_CHANGE} % from the tempo of the mix ({60 / beat:.1f} bpm). "
            "Fix: give songs of a closer tempo, or another tempo"
        )
    return stretch


def _sound_around(
    layer: SnappedLayer, stretch: float, beat: Seconds
) -> tuple[Seconds, Seconds]:
    asked = layer.asked
    unfaded = 0 if asked.fade_in else SHORTEST_FADE_SECONDS
    before = min(asked.lead_in * beat + unfaded, layer.start / stretch)
    after = min(asked.tail * beat, (layer.source.length - layer.end) / stretch)
    return before, max(after, 0)


def _part(layer: PlacedLayer) -> JoinedPart:
    piece = layer.piece
    return JoinedPart(
        song=piece.asked.name,
        sound_hash=piece.source.sound_hash,
        start=round(piece.start, 3),
        end=round(piece.end, 3),
        semitones=piece.asked.semitones,
        tempo_change=percent_change(piece.stretch),
        gain_db=round(piece.gain_db, 2),
        at=round(layer.at, 3),
    )


def plan_mix(plan: MixPlan, sources: dict[str, SourceSong]) -> Mix:
    snapped = [_snap(layer, sources[layer.song]) for layer in plan.layers]
    beat = 60 / plan.tempo if plan.tempo else _middle_beat(snapped)
    wanted = sources[plan.layers[0].song].loudness
    pieces = []
    for layer in snapped:
        stretch = _stretch(layer, beat)
        before, after = _sound_around(layer, stretch, beat)
        level = gain_to(wanted, layer.source.loudness)
        asked = AskedPart(
            layer.asked.song, layer.start, layer.end, layer.asked.semitones
        )
        pieces.append(
            Piece(
                asked,
                layer.source,
                layer.start,
                layer.end,
                stretch,
                level + layer.asked.gain_db,
                before,
                after,
            )
        )
    starts = [
        layer.asked.at_beat * beat - piece.run_before
        for layer, piece in zip(snapped, pieces, strict=True)
    ]
    origin = -min(starts)
    layers = [
        PlacedLayer(layer.asked, piece, origin + layer.asked.at_beat * beat)
        for layer, piece in zip(snapped, pieces, strict=True)
    ]
    if max(layer.ends for layer in layers) > LONGEST_SECONDS:
        raise UserError("The mix would be over an hour. Fix: mix less")
    return Mix(beat, origin, layers, [_part(layer) for layer in layers])


def _fade_samples(beats: float, beat: Seconds, samples: int) -> int:
    seconds = max(beats * beat, SHORTEST_FADE_SECONDS)
    return round(min(seconds * JOIN_RATE, samples))


def _layer_filters(layer: PlacedLayer, beat: Seconds) -> list[str]:
    samples = layer.piece.samples
    fade_in = _fade_samples(layer.asked.fade_in, beat, samples)
    fade_out = _fade_samples(layer.asked.fade_out, beat, samples)
    return [
        *piece_filters(layer.piece),
        f"afade=t=in:ns={fade_in}:curve=qsin",
        f"afade=t=out:ss={samples - fade_out}:ns={fade_out}:curve=qsin",
        f"adelay=delays={round(layer.begins * JOIN_RATE)}S:all=1",
    ]


def mix_filter(mix: Mix) -> str:
    lines = [
        f"[{number}:a:0]{','.join(_layer_filters(layer, mix.beat))}[l{number}]"
        for number, layer in enumerate(mix.layers)
    ]
    names = "".join(f"[l{number}]" for number in range(len(mix.layers)))
    lines.append(f"{names}amix=inputs={len(mix.layers)}:normalize=0,{limiter(0)}[out]")
    return ";".join(lines)


def _off_in_window(heard: list[Seconds], beat: Seconds) -> Seconds:
    gap = median(later - earlier for earlier, later in pairwise(heard))
    unit = beat / 2 ** max(round(math.log2(beat / gap)), 0) if gap > 0 else beat
    return median(abs(time - round(time / unit) * unit) for time in heard)


def _beats_off(
    layer: PlacedLayer, mix: Mix, heard: Sequence[Seconds]
) -> tuple[Seconds, Seconds] | None:
    window = CHECKED_BEATS * mix.beat
    first = layer.at - mix.beat / 4
    windows: dict[int, list[Seconds]] = {}
    for time in sorted(heard):
        if first <= time < layer.ends:
            number = int((time - first) // window)
            windows.setdefault(number, []).append(time - mix.origin)
    off = [
        (_off_in_window(times, mix.beat), times[0] + mix.origin)
        for times in windows.values()
        if len(times) >= FEWEST_CHECKED_BEATS
    ]
    if not off:
        return None
    worst, at = max(off)
    return round(worst, 3), round(at, 2)


def _heard_in_song(layer: PlacedLayer) -> Span:
    piece = layer.piece
    first = piece.start - piece.run_before * piece.stretch
    last = piece.end + piece.run_after * piece.stretch
    return max(first, 0), min(last, piece.source.length)


def _cut_words(layer: PlacedLayer, words: TimedWords) -> list[str]:
    edges = _heard_in_song(layer)
    return [
        text
        for start, end, text in words
        if any(
            start + BEAT_ROUNDING_SECONDS < edge < end - BEAT_ROUNDING_SECONDS
            for edge in edges
        )
    ]


def _sung_in_mix(layer: PlacedLayer, words: TimedWords) -> list[Span]:
    first, last = _heard_in_song(layer)

    def in_mix(time: Seconds) -> Seconds:
        return layer.at + (time - layer.piece.start) / layer.piece.stretch

    return [
        (in_mix(max(start, first)), in_mix(min(end, last)))
        for start, end, _ in words
        if max(start, first) < min(end, last)
    ]


def _union(spans: list[Span]) -> list[Span]:
    merged: list[Span] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _shared_seconds(one: list[Span], other: list[Span]) -> Seconds:
    return sum(
        max(0, min(end, other_end) - max(start, other_start))
        for start, end in _union(one)
        for other_start, other_end in _union(other)
    )


def _sound_at_once(one: PlacedLayer, other: PlacedLayer) -> bool:
    return one.begins < other.ends and other.begins < one.ends


def _sung_over(
    number: int,
    mix: Mix,
    sung: list[list[Span] | None],
) -> dict[str, Seconds] | None:
    mine = sung[number]
    beside: dict[str, list[Span]] = {}
    for other, layer in enumerate(mix.layers):
        if other == number or not _sound_at_once(mix.layers[number], layer):
            continue
        theirs = sung[other]
        if theirs is None:
            return None
        beside.setdefault(layer.asked.song, []).extend(theirs)
    if mine is None:
        return None
    shared = {name: _shared_seconds(mine, spans) for name, spans in beside.items()}
    return {name: round(seconds, 2) for name, seconds in shared.items() if seconds}


def _layer_name(number: int, mix: Mix) -> str:
    return f"Layer {number + 1} ({mix.layers[number].asked.song})"


def _layer_warnings(
    name: str, check: dict[str, Any], limits: CheckSettings
) -> list[str]:
    found = []
    if abs(check["tempo_change"]) > limits.mix_tempo_change:
        found.append(
            f"{name} changes tempo by {check['tempo_change']:+g} %. "
            "Fix: a tempo nearer to this song's, or a song of a closer tempo"
        )
    if abs(check["semitones"]) > limits.mix_key_move:
        found.append(
            f"{name} moves by {check['semitones']:+d} semitones. Fix: move it less"
        )
    if (check["beats_off"] or 0) > limits.mix_beats_off:
        found.append(
            f"{name} is {check['beats_off']:g} s off the grid from "
            f"{check['beats_off_at']:g} s of the mix, or has no clear beat there. Fix: if the "
            "beat is clear there, take a part with a steadier beat, or other edges"
        )
    if check["cut_words"]:
        found.append(
            f"{name} cuts through {len(check['cut_words'])} sung words. "
            "Fix: move start, end, lead_in or tail into a gap between lines"
        )
    return found


def _voice_warnings(
    mix: Mix, sung: list[list[Span] | None], limits: CheckSettings
) -> list[str]:
    found = []
    for one, other in combinations(range(len(mix.layers)), 2):
        mine, theirs = sung[one], sung[other]
        if mine is None or theirs is None:
            continue
        seconds = _shared_seconds(mine, theirs)
        if seconds > limits.mix_two_voices:
            found.append(
                f"{_layer_name(one, mix)} and layer {other + 1} "
                f"({mix.layers[other].asked.song}) sing at once for {seconds:.1f} s. "
                "Fix: move one so that only one voice sings"
            )
    return found


def mix_checks(
    mix: Mix,
    heard_beats: Sequence[Seconds],
    words: dict[str, TimedWords | None],
    limits: CheckSettings,
) -> tuple[list[dict[str, Any]], list[str]]:
    sung = []
    for layer in mix.layers:
        timed = words[layer.asked.song]
        sung.append(None if timed is None else _sung_in_mix(layer, timed))
    checks, warnings = [], []
    for number, layer in enumerate(mix.layers):
        timed = words[layer.asked.song]
        off = _beats_off(layer, mix, heard_beats)
        check = {
            "song": layer.asked.song,
            "tempo_change": mix.parts[number].tempo_change,
            "semitones": layer.asked.semitones,
            "beats_off": off and off[0],
            "beats_off_at": off and off[1],
            "cut_words": None if timed is None else _cut_words(layer, timed),
            "sung_over": _sung_over(number, mix, sung),
        }
        checks.append(check)
        warnings += _layer_warnings(_layer_name(number, mix), check, limits)
    return checks, warnings + _voice_warnings(mix, sung, limits)
