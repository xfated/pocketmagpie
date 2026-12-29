import re
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import NamedTuple

import numpy as np

from pocketmagpie.song import LONGEST_SECONDS
from pocketmagpie.sound.loudness import limiter
from pocketmagpie.state import Seconds, State, UserError

# Beat times are only good to 20 ms (the model works at 50 frames a second), so tempo and
# join points come from a line through several beats.
FEWEST_FIT_BEATS = 4
MOST_FIT_BEATS = 16
MOST_GAP_OFF_SHARE = 0.2
MOST_BEAT_OFF_SHARE = 0.2
BEAT_EDGE_SECONDS = 0.05
BEAT_ROUNDING_SECONDS = 0.02
MOST_TEMPO_CHANGE = 25
MOST_SEMITONES = 6
SHORTEST_FADE_SECONDS = 0.01
JOIN_RATE = 48000
FULL_SCALE_DECIBELS = 0

_NUMBER = r"(\d+(?:\.\d+)?)?"
RANGE = re.compile(rf"{_NUMBER}-{_NUMBER}")
SEMITONES = re.compile(r"[+-]\d+")
PART_HELP = (
    "NAME, NAME:START-END, NAME:START- or NAME:-END in seconds, then :+2 or :-3 to move "
    "it by semitones. The range comes first: a whole song moved up is NAME:0-:+2"
)


class JoinedPart(State):
    song: str
    sound_hash: str
    start: Seconds
    end: Seconds
    semitones: int
    tempo_change: float
    gain_db: float
    at: Seconds
    stem: str | None = None


class AskedPart(NamedTuple):
    name: str
    start: Seconds | None
    end: Seconds | None
    semitones: int


class SourceSong(NamedTuple):
    path: Path
    sound_hash: str
    length: Seconds
    beats: list[Seconds]
    loudness: float | None


class BeatLine(NamedTuple):
    period: Seconds
    origin: Seconds

    def nearest(self, time: Seconds, length: Seconds) -> Seconds:
        number = round((time - self.origin) / self.period)
        found = self.origin + number * self.period
        if found < -BEAT_ROUNDING_SECONDS:
            found += self.period
        elif found > length + BEAT_ROUNDING_SECONDS:
            found -= self.period
        return min(max(found, 0), length)


@dataclass
class Piece:
    asked: AskedPart
    source: SourceSong
    start: Seconds
    end: Seconds
    stretch: float = 1
    gain_db: float = 0
    run_before: Seconds = 0
    run_after: Seconds = 0

    @property
    def length(self) -> Seconds:
        return (self.end - self.start) / self.stretch

    @property
    def samples(self) -> int:
        return round((self.run_before + self.length + self.run_after) * JOIN_RATE)


class Fade(NamedTuple):
    samples: int
    curve: str


class Plan(NamedTuple):
    pieces: list[Piece]
    fades: list[Fade]
    parts: list[JoinedPart]


def read_part(text: str) -> AskedPart:
    refused = UserError(f"{text!r} is not a part. Fix: write {PART_HELP}")
    name, *fields = text.split(":")
    if not name or len(fields) > 2:
        raise refused
    span = RANGE.fullmatch(fields[0]) if fields else None
    moved = fields[1] if len(fields) == 2 else "+0"
    if (fields and not span) or not SEMITONES.fullmatch(moved):
        raise refused
    if abs(int(moved)) > MOST_SEMITONES:
        raise UserError(
            f"{text}: {MOST_SEMITONES} semitones is the most. Fix: move it less"
        )
    start, end = span.groups() if span else (None, None)
    return AskedPart(
        name,
        None if start is None else float(start),
        None if end is None else float(end),
        int(moved),
    )


def _best_anchor(support: np.ndarray, times: np.ndarray, near: Seconds | None) -> int:
    if near is not None:
        closest = np.argsort(np.abs(times - near))[:FEWEST_FIT_BEATS]
        best = int(closest[np.argmax(support[closest])])
        if support[best] >= FEWEST_FIT_BEATS:
            return best
    return int(np.argmax(support))


def beat_line(
    beats: Sequence[Seconds],
    where: str = "This part",
    near: Seconds | None = None,
) -> BeatLine:
    refused = UserError(
        f"{where} has fewer than {FEWEST_FIT_BEATS} beats on one beat length. "
        "Fix: take a longer part, or one with a steadier beat"
    )
    if len(beats) < FEWEST_FIT_BEATS:
        raise refused
    times = np.asarray(beats, float)
    gaps = np.diff(times)
    usual = median(gaps)
    near_usual = gaps[np.abs(gaps - usual) <= MOST_GAP_OFF_SHARE * usual]
    if not len(near_usual):
        raise refused
    period = near_usual.mean()
    counted = (times[None, :] - times[:, None]) / period
    fitting = np.abs(counted - np.round(counted)) <= MOST_BEAT_OFF_SHARE
    anchor = _best_anchor(fitting.sum(axis=1), times, near)
    used = fitting[anchor]
    if used.sum() < FEWEST_FIT_BEATS:
        raise refused
    period, origin = np.polyfit(np.round(counted[anchor][used]), times[used], 1)
    return BeatLine(float(period), float(origin))


def line_near(
    name: str,
    beats: Sequence[Seconds],
    start: Seconds,
    end: Seconds,
    time: Seconds,
) -> BeatLine:
    inside = [
        b for b in beats if start - BEAT_EDGE_SECONDS <= b <= end + BEAT_EDGE_SECONDS
    ]
    nearest = sorted(inside, key=lambda b: abs(b - time))[:MOST_FIT_BEATS]
    return beat_line(sorted(nearest), f"{name} in {start:g}-{end:g} s", time)


def fold_to_same_tempo(ratios: np.ndarray) -> np.ndarray:
    return np.asarray(ratios / 2 ** np.round(np.log2(ratios)))


def stretch_to(wanted_beat: Seconds, beat: Seconds) -> float:
    return float(fold_to_same_tempo(np.asarray(beat / wanted_beat)))


def too_far(stretches: np.ndarray) -> np.ndarray:
    return np.asarray(np.abs(stretches - 1) * 100 > MOST_TEMPO_CHANGE)


def refuse_far_tempo(
    first: str, first_beat: Seconds, other: str, other_beat: Seconds
) -> None:
    if too_far(np.asarray(stretch_to(first_beat, other_beat))):
        raise UserError(
            f"The tempo of {other} ({60 / other_beat:.1f} bpm) is more than "
            f"{MOST_TEMPO_CHANGE} % from that of {first} ({60 / first_beat:.1f} bpm). "
            "Fix: join songs of a closer tempo"
        )


def percent_change(ratio: float) -> float:
    return round((ratio - 1) * 100, 2)


def gain_to(wanted: float | None, found: float | None) -> float:
    return 0 if wanted is None or found is None else wanted - found


def piece_of(asked: AskedPart, source: SourceSong) -> Piece:
    start = 0 if asked.start is None else asked.start
    end = source.length if asked.end is None else asked.end
    if end > source.length + 0.01 or start >= source.length:
        raise UserError(
            f"The part {start:g}-{end:g} s is outside {asked.name}, which is "
            f"{source.length:.2f} s long. Fix: take a part inside it"
        )
    if start >= end:
        raise UserError(
            f"A part of {asked.name} must start before its end ({start:g}-{end:g}). "
            "Fix: swap them"
        )
    return Piece(asked, source, start, min(end, source.length))


def _line_in(piece: Piece, time: Seconds) -> BeatLine:
    return line_near(piece.asked.name, piece.source.beats, piece.start, piece.end, time)


def _snap_and_stretch(pieces: list[Piece]) -> Seconds:
    first, last = pieces[0], pieces[-1]
    beat = _line_in(first, first.end).period
    for piece in pieces:
        entering = None if piece is first else _line_in(piece, piece.start)
        leaving = None if piece is last else _line_in(piece, piece.end)
        if entering and piece.asked.name != first.asked.name:
            refuse_far_tempo(first.asked.name, beat, piece.asked.name, entering.period)
            piece.stretch = stretch_to(beat, entering.period)
        if entering:
            piece.start = entering.nearest(piece.start, piece.source.length)
        if leaving:
            piece.end = leaving.nearest(piece.end, piece.source.length)
    return beat


def _fade_pieces(pieces: list[Piece], wanted: Seconds) -> list[Fade]:
    fades = []
    for before, after in pairwise(pieces):
        room_after = (before.source.length - before.end) / before.stretch
        room_before = after.start / after.stretch
        run = max(
            0,
            min(max(wanted, SHORTEST_FADE_SECONDS) / 2, room_after, room_before),
        )
        before.run_after = after.run_before = run
        seconds = max(2 * run, SHORTEST_FADE_SECONDS)
        curve = "tri" if before.asked.name == after.asked.name else "qsin"
        fades.append(Fade(round(seconds * JOIN_RATE), curve))
    return fades


def _refuse_short(pieces: list[Piece], fades: list[Fade]) -> None:
    edges = [0, *(fade.samples for fade in fades), 0]
    for piece, before, after in zip(pieces, edges[:-1], edges[1:], strict=True):
        if piece.end <= piece.start or piece.samples < before + after:
            raise UserError(
                f"The part {piece.start:.2f}-{piece.end:.2f} s of {piece.asked.name} is "
                "shorter than its fades. Fix: take a longer part or fewer --fade-beats"
            )


def _level(piece: Piece, first: Piece) -> float:
    if piece.asked.name == first.asked.name:
        return 0
    return gain_to(first.source.loudness, piece.source.loudness)


def plan_join(
    asked: list[AskedPart], sources: dict[str, SourceSong], fade_beats: float
) -> Plan:
    pieces = [piece_of(part, sources[part.name]) for part in asked]
    beat = _snap_and_stretch(pieces)
    fades = _fade_pieces(pieces, fade_beats * beat)
    _refuse_short(pieces, fades)
    total, starts = pieces[0].samples, [0.0]
    for piece, fade in zip(pieces[1:], fades, strict=True):
        starts.append(total - fade.samples / 2)
        total += piece.samples - fade.samples
    if total / JOIN_RATE > LONGEST_SECONDS:
        raise UserError("The joined song would be over an hour. Fix: join less")
    parts = []
    for piece, start in zip(pieces, starts, strict=True):
        piece.gain_db = _level(piece, pieces[0])
        parts.append(
            JoinedPart(
                song=piece.asked.name,
                sound_hash=piece.source.sound_hash,
                start=round(piece.start, 3),
                end=round(piece.end, 3),
                semitones=piece.asked.semitones,
                tempo_change=percent_change(piece.stretch),
                gain_db=round(piece.gain_db, 2),
                at=round(start / JOIN_RATE, 3),
            )
        )
    return Plan(pieces, fades, parts)


def piece_filters(
    piece: Piece, *, file_start: Seconds = 0, keeps_voice_shape: bool = False
) -> list[str]:
    start = piece.start - piece.run_before * piece.stretch - file_start
    end = piece.end + piece.run_after * piece.stretch - file_start
    filters = [
        f"aformat=sample_fmts=fltp:sample_rates={JOIN_RATE}:channel_layouts=stereo",
        f"atrim=start={max(start, 0):.6f}:end={end:.6f}",
        "asetpts=PTS-STARTPTS",
    ]
    pitch = 2 ** (piece.asked.semitones / 12)
    if piece.stretch != 1 or pitch != 1:
        # As in the mixes of split songs that a listener approved.
        shaped = ":formant=preserved:pitchq=quality:transients=mixed"
        filters.append(
            f"rubberband=tempo={piece.stretch:.8f}:pitch={pitch:.8f}"
            f"{shaped if keeps_voice_shape and pitch != 1 else ''}"
        )
    if piece.gain_db:
        filters.append(f"volume={piece.gain_db:.3f}dB")
    return [*filters, "apad", f"atrim=end_sample={piece.samples}"]


def join_filter(plan: Plan) -> str:
    lines = [
        f"[{number}:a:0]{','.join(piece_filters(piece))}[p{number}]"
        for number, piece in enumerate(plan.pieces)
    ]
    made = "p0"
    for number, fade in enumerate(plan.fades, 1):
        lines.append(
            f"[{made}][p{number}]acrossfade=ns={fade.samples}"
            f":c1={fade.curve}:c2={fade.curve}[j{number}]"
        )
        made = f"j{number}"
    lines.append(f"[{made}]{limiter(FULL_SCALE_DECIBELS)}[out]")
    return ";".join(lines)
