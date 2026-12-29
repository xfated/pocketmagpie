import math
from collections.abc import Sequence
from dataclasses import replace
from itertools import combinations, pairwise
from pathlib import Path
from statistics import geometric_mean, median
from typing import Any, NamedTuple

import numpy as np
from pydantic import Field, ValidationError

from pocketmagpie.song import LONGEST_SECONDS, RATE, mean_power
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
from pocketmagpie.song_stems import (
    SONG_WITHOUT,
    SPLIT_RATE,
    Split,
    Stem,
    Wanted,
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
LEVEL_BEATS = 8
QUIETEST_POWER_SHARE = 1e-6
FEWEST_CHECKED_BEATS = 4
SPLIT_EDGE_SECONDS = 0.1
CUT_VOICE_UNDER_DB = 15
SAME_MOMENT_SECONDS = 0.05
MOST_UNDER_LOUDNESS_DB = 20
RAW_STEM_INPUT = ("-f", "f32le", "-ar", str(SPLIT_RATE), "-ac", "2")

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
    stem: Stem | None = None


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
    file: Path
    file_start: Seconds = 0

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
    cut_voice_edges: tuple[tuple[int, str], ...] = ()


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
        stem=layer.asked.stem,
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
        PlacedLayer(
            layer.asked, piece, origin + layer.asked.at_beat * beat, piece.source.path
        )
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
        *piece_filters(
            layer.piece,
            file_start=layer.file_start,
            keeps_voice_shape=layer.asked.stem is not None,
        ),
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


def _has_voice(stem: Stem | None) -> bool:
    return stem in (None, "voice")


def _wanted_of(layer: PlacedLayer) -> Wanted:
    first, last = _heard_in_song(layer)
    assert layer.asked.stem is not None
    return Wanted(
        layer.asked.song,
        layer.asked.stem,
        max(first - SPLIT_EDGE_SECONDS, 0),
        min(last + SPLIT_EDGE_SECONDS, layer.piece.source.length),
    )


def _shared_mix_seconds(one: PlacedLayer, other: PlacedLayer) -> Seconds:
    return max(0, min(one.ends, other.ends) - max(one.begins, other.begins))


class BandUnderVoice(NamedTuple):
    bands: list[int]
    voices: list[int]


def _bands_under_voices(mix: Mix) -> list[BandUnderVoice]:
    voices = [n for n, layer in enumerate(mix.layers) if layer.asked.stem == "voice"]
    found: dict[tuple[str, str], BandUnderVoice] = {}
    for number, layer in enumerate(mix.layers):
        if _has_voice(layer.asked.stem):
            continue
        shared: dict[str, Seconds] = {}
        for voice in voices:
            song = mix.layers[voice].asked.song
            seconds = _shared_mix_seconds(layer, mix.layers[voice])
            if song != layer.asked.song and seconds > mix.beat / 2:
                shared[song] = shared.get(song, 0) + seconds
        if not shared:
            continue
        under = max(shared, key=shared.__getitem__)
        group = found.setdefault((layer.asked.song, under), BandUnderVoice([], []))
        group.bands.append(number)
        group.voices.extend(
            voice
            for voice in voices
            if mix.layers[voice].asked.song == under
            and voice not in group.voices
            and _shared_mix_seconds(layer, mix.layers[voice]) > mix.beat / 2
        )
    return [
        group
        for group in found.values()
        if any(mix.layers[n].asked.stem in SONG_WITHOUT for n in group.bands)
    ]


def wanted_stems(mix: Mix) -> list[Wanted]:
    wanted = [_wanted_of(layer) for layer in mix.layers if layer.asked.stem]
    for group in _bands_under_voices(mix):
        wanted += [
            _wanted_of(mix.layers[n])._replace(stem="music") for n in group.voices
        ]
    return wanted


def _music_level(split: Split, mix: Mix, numbers: list[int]) -> float | None:
    heard = _union([_heard_in_song(mix.layers[n]) for n in numbers])
    name = mix.layers[numbers[0]].asked.song
    samples = np.concatenate(
        [split.samples(name, "music", start, end) for start, end in heard]
    )
    power = mean_power(samples)
    if power <= 0:
        return None
    level = 10 * math.log10(power)
    loudness = mix.layers[numbers[0]].piece.source.loudness
    if loudness is not None and level < loudness - MOST_UNDER_LOUDNESS_DB:
        return None
    return level


def _band_gains(split: Split, mix: Mix) -> dict[int, float]:
    gains = {}
    for group in _bands_under_voices(mix):
        needing = [n for n in group.bands if mix.layers[n].asked.stem in SONG_WITHOUT]
        home = _music_level(split, mix, group.voices)
        found = _music_level(split, mix, needing)
        if home is None or found is None:
            continue
        voice = mix.layers[group.voices[0]]
        song_gain = voice.piece.gain_db - voice.asked.gain_db
        for n in group.bands:
            gains[n] = song_gain + home - found + mix.layers[n].asked.gain_db
    return gains


def _song_time(layer: PlacedLayer, at: Seconds) -> Seconds:
    return layer.piece.start + (at - layer.at) * layer.piece.stretch


def _voice_carries_on(mix: Mix, number: int, at: Seconds, edge: str) -> bool:
    layer = mix.layers[number]
    outward = -SAME_MOMENT_SECONDS if edge == "start" else SAME_MOMENT_SECONDS
    return any(
        other.asked.song == layer.asked.song
        and _has_voice(other.asked.stem)
        and abs(_song_time(other, at) - _song_time(layer, at)) < SAME_MOMENT_SECONDS
        and other.begins < at + outward < other.ends
        for n, other in enumerate(mix.layers)
        if n != number
    )


def _cut_voice_edges(split: Split, mix: Mix) -> tuple[tuple[int, str], ...]:
    found = []
    for number, layer in enumerate(mix.layers):
        if layer.asked.stem != "voice":
            continue
        name, length = layer.asked.song, layer.piece.source.length
        first, last = _heard_in_song(layer)
        level = mean_power(split.samples(name, "voice", first, last))
        most = level * 10 ** (-CUT_VOICE_UNDER_DB / 10)
        for edge, time, at in (
            ("start", first, layer.begins),
            ("end", last, layer.ends),
        ):
            before = split.samples(
                name, "voice", max(time - SPLIT_EDGE_SECONDS, 0), time
            )
            after = split.samples(
                name, "voice", time, min(time + SPLIT_EDGE_SECONDS, length)
            )
            is_inside_song = 0 < time < length - SAME_MOMENT_SECONDS
            if (
                is_inside_song
                and min(mean_power(before), mean_power(after)) > most
                and not _voice_carries_on(mix, number, at, edge)
            ):
                found.append((number, edge))
    return tuple(found)


def with_stems(mix: Mix, split: Split, work: Path) -> Mix:
    gains = _band_gains(split, mix)
    layers = []
    for number, layer in enumerate(mix.layers):
        if layer.asked.stem:
            name, stem, start, end = _wanted_of(layer)
            file = work / f"layer-{number}.f32"
            split.samples(name, stem, start, end).astype("<f4").tofile(file)
            piece = replace(layer.piece, gain_db=gains.get(number, layer.piece.gain_db))
            layer = layer._replace(
                piece=piece,
                file=file,
                file_start=round(start * SPLIT_RATE) / SPLIT_RATE,
            )
        layers.append(layer)
    return mix._replace(
        layers=layers,
        parts=[_part(layer) for layer in layers],
        cut_voice_edges=_cut_voice_edges(split, mix),
    )


def input_args(mix: Mix) -> list[str | Path]:
    return [
        arg
        for layer in mix.layers
        for arg in (*(RAW_STEM_INPUT if layer.asked.stem else ()), "-i", layer.file)
    ]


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
    if not _has_voice(mix.layers[number].asked.stem):
        return {}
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


def mix_levels(mix: Mix, samples: np.ndarray) -> list[dict[str, float]]:
    whole = mean_power(samples)
    length = len(samples) / RATE
    window = LEVEL_BEATS * mix.beat
    levels = []
    for number in range(math.ceil((length - mix.origin) / window)):
        at = mix.origin + number * window
        starts, ends = max(at, 0), min(at + window - SHORTEST_FADE_SECONDS, length)
        if ends - starts < mix.beat:
            continue
        part = samples[round(starts * RATE) : round(ends * RATE)]
        power = max(mean_power(part), whole * QUIETEST_POWER_SHARE)
        levels.append(
            {
                "at_beat": number * LEVEL_BEATS,
                "at": round(starts, 2),
                "level_db": round(10 * math.log10(power / whole), 1),
            }
        )
    return levels


def _layer_name(number: int, mix: Mix) -> str:
    return f"Layer {number + 1} ({mix.layers[number].asked.song})"


def _key_move_fix(stem: Stem | None) -> str | None:
    if _has_voice(stem):
        return "move it less"
    if stem in ("music", "drums"):
        return "move music_without_drums, and lay drums beside it without semitones"
    return None


def _layer_warnings(
    name: str, check: dict[str, Any], limits: CheckSettings
) -> list[str]:
    found = []
    if abs(check["tempo_change"]) > limits.mix_tempo_change:
        found.append(
            f"{name} changes tempo by {check['tempo_change']:+g} %. "
            "Fix: a tempo nearer to this song's, or a song of a closer tempo"
        )
    if abs(check["semitones"]) > limits.mix_key_move and (
        fix := _key_move_fix(check["stem"])
    ):
        found.append(f"{name} moves by {check['semitones']:+d} semitones. Fix: {fix}")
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


def _cut_voice_warnings(mix: Mix) -> list[str]:
    fixes = {"start": "start or lead_in", "end": "end or tail"}
    return [
        f"{_layer_name(number, mix)} {edge}s while its voice is singing. Fix: move "
        f"{fixes[edge]} into a pause of the voice, as `pmag songs over` gives them"
        for number, edge in mix.cut_voice_edges
    ]


def mix_checks(
    mix: Mix,
    heard_beats: Sequence[Seconds],
    words: dict[str, TimedWords | None],
    limits: CheckSettings,
) -> tuple[list[dict[str, Any]], list[str]]:
    sung: list[list[Span] | None] = []
    for layer in mix.layers:
        timed = words[layer.asked.song]
        if not _has_voice(layer.asked.stem):
            sung.append([])
            continue
        sung.append(None if timed is None else _sung_in_mix(layer, timed))
    checks, warnings = [], []
    for number, layer in enumerate(mix.layers):
        timed = words[layer.asked.song]
        off = _beats_off(layer, mix, heard_beats)
        if not _has_voice(layer.asked.stem):
            cut_words: list[str] | None = []
        else:
            cut_words = None if timed is None else _cut_words(layer, timed)
        check = {
            "song": layer.asked.song,
            "stem": layer.asked.stem,
            "tempo_change": mix.parts[number].tempo_change,
            "semitones": layer.asked.semitones,
            "beats_off": off and off[0],
            "beats_off_at": off and off[1],
            "cut_words": cut_words,
            "sung_over": _sung_over(number, mix, sung),
        }
        checks.append(check)
        warnings += _layer_warnings(_layer_name(number, mix), check, limits)
    warnings += _cut_voice_warnings(mix)
    return checks, warnings + _voice_warnings(mix, sung, limits)
