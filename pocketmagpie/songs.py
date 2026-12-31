import os
import re
from bisect import bisect_right
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, NamedTuple

import numpy as np
from pydantic import AwareDatetime, Field

from pocketmagpie.describe import Described, described
from pocketmagpie.library import (
    Library,
    hash_of,
    name_rule,
    odd_record,
    plain_record,
    read_once_until_changed,
    record_file,
    write_with_record,
)
from pocketmagpie.notes import checked_text
from pocketmagpie.project import SongSettings, project_settings
from pocketmagpie.song import (
    FLAC_RATE,
    Beats,
    BeatTimes,
    NoBeats,
    decode_song,
    load_song,
    load_source,
    place_song,
    song_facts,
    song_source,
    to_flac,
)
from pocketmagpie.song_cuts import (
    ROUNDED_HALF_STEP,
    Cut,
    Proposals,
    heard_whole_song,
    merged,
    propose_cuts,
)
from pocketmagpie.song_join import (
    JOIN_RATE,
    JoinedPart,
    Piece,
    SourceSong,
    fold_to_same_tempo,
    gain_to,
    join_filter,
    line_near,
    percent_change,
    plan_join,
    read_part,
    refuse_far_tempo,
    stretch_to,
    too_far,
)
from pocketmagpie.song_match import (
    Heard,
    Span,
    best_places,
    downbeat_times,
    hear,
    key_between,
    on_one_beat_length,
)
from pocketmagpie.song_mix import (
    TimedWords,
    input_args,
    mix_checks,
    mix_filter,
    mix_levels,
    plan_mix,
    read_mix,
    wanted_stems,
    with_stems,
)
from pocketmagpie.song_over import OverSong, find_places
from pocketmagpie.song_stems import SongSound, split
from pocketmagpie.sound.labels import listened
from pocketmagpie.sound.library import (
    MOST_SOUND_BYTES,
    SoundRecord,
    edit_sound,
    find_same_sound,
    read_sound,
    sounds,
    store_sound,
    to_wav,
)
from pocketmagpie.sound.loudness import LOUDNESS_METER, measured_loudness
from pocketmagpie.state import (
    AUDIO,
    VIDEO,
    CheckSettings,
    Folder,
    HealthSettings,
    Seconds,
    State,
    UserError,
    Word,
    ask_user_to,
    file_sha256,
    locked,
    refuse_claude,
    refuse_devices,
)
from pocketmagpie.tools import run_tool

SONG_NAME = name_rule("a-z0-9_")
SONG_SOURCES = AUDIO | VIDEO
MOST_SOURCE_BYTES = 16 * 2**30
MIN_CUT_SONG_SECONDS: Seconds = 1
MOST_TITLE_LENGTH = 60
STEREO_16_BIT_BYTES_PER_SECOND = FLAC_RATE * 2 * 2
LONGEST_SOUND_TRACK_SECONDS = MOST_SOUND_BYTES // STEREO_16_BIT_BYTES_PER_SECOND
ASKED = "asked"
# ebur128 reports silence as this.
SILENT_LUFS = -70
MOST_SNAP_SECONDS: Seconds = 0.1
INHERITED = {
    "source",
    "licence",
    "credit",
    "cleared",
    "tags",
    "description",
    "from_reference",
    "title",
}


class LyricLine(State):
    start: Seconds
    end: Seconds
    text: str
    words: list[Word] = Field(default_factory=list)


class Lyrics(State):
    transcriber: str
    model: str
    language: str
    lines: list[LyricLine]


class KeptSong(Described):
    source: str
    added: AwareDatetime
    sound_hash: str
    length: Seconds
    tempo: float | None = None
    beats: list[Seconds]
    downbeats: list[Seconds]
    bands: str
    licence: str | None = None
    credit: str | None = None
    cleared: bool | None = None
    from_reference: str | None = None
    proposed: list[Cut] = Field(default_factory=list)
    checked: list[str] = Field(default_factory=list)
    cut_from: str | None = None
    cut_from_hash: str | None = None
    cuts: list[Cut] = Field(default_factory=list)
    lyrics: Lyrics | None = None
    joined: list[JoinedPart] = Field(default_factory=list)
    title: str | None = None


def _distinct(values: Sequence[str | None], separator: str) -> list[str]:
    return list(
        dict.fromkeys(
            part for value in values if value for part in value.split(separator)
        )
    )


def joined_rights(records: Sequence[KeptSong]) -> dict[str, Any]:
    cleared = [record.cleared for record in records]
    licences = [record.licence for record in records]
    sources = _distinct([record.source for record in records], " + ")
    credits = _distinct([record.credit for record in records], "; ")
    references = _distinct([record.from_reference for record in records], ", ")
    return {
        "source": " + ".join(sources),
        "licence": None if None in licences else " + ".join(_distinct(licences, " + ")),
        "credit": "; ".join(credits) or None,
        "cleared": False if False in cleared else None if None in cleared else True,
        "from_reference": ", ".join(references) or None,
    }


class Kept(NamedTuple):
    name: str
    path: Path
    new: bool
    is_sound: bool = False


_load_shared_record = read_once_until_changed(KeptSong.load)


def read_kept(path: Path) -> KeptSong:
    if path.is_symlink():
        raise UserError(f"{path.name} is a link. Fix: remove the link")
    refuse_devices(path)
    # Only a plain record is read, so a link can't show another file's text.
    if record := plain_record(path):
        try:
            return _load_shared_record(record)
        except UserError:
            pass
    raise UserError(
        f"{path.stem} has no record that can be read. Fix: move {path.name} out of "
        "~/.pocketmagpie/songs and take the song again"
    )


songs = Library(
    kind="song",
    folder_name="songs",
    suffixes=SONG_SOURCES,
    most_bytes=MOST_SOURCE_BYTES,
    name_rule=SONG_NAME,
    name_help="letters, digits or _",
    read_facts=read_kept,
    stored_suffix=".flac",
)


class PlacedSong(NamedTuple):
    name: str
    record: KeptSong


def hash_sound(flac: Path) -> str:
    printed = run_tool(
        "ffmpeg", "-i", flac, "-map", "0:a:0", "-f", "hash", "-hash", "sha256"
    )
    found = re.search(rb"SHA256=([0-9a-f]{64})", printed)
    if not found:
        raise UserError(f"{flac.name} can't be read as sound")
    return f"sha256:{found[1].decode()}"


def find_kept(sound_hash: str) -> Kept | None:
    for name, path, record in songs.entries():
        if record.sound_hash == sound_hash:
            return Kept(name, path, new=False)
    return None


def find_kept_file(sha256: str, size: int) -> Kept | None:
    for name, path, _ in songs.entries():
        if path.stat().st_size == size and "sha256:" + file_sha256(path) == sha256:
            return Kept(name, path, new=False)
    return None


def keep(
    source: Path,
    name: str | None,
    *,
    licence: str | None = None,
    credit: str | None = None,
    cleared: bool | None = None,
    or_sound: bool = False,
) -> Kept:
    songs.refuse_linked()
    if or_sound:
        sounds.refuse_linked()
    source = source.expanduser().resolve()
    songs.check_source(source)
    rights = {"licence": licence, "credit": credit, "cleared": cleared}
    if name is not None:
        songs.check_name(name)
    songs.folder.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        flac = Path(work).resolve() / "song.flac"
        to_flac(source, flac)
        keep_song = partial(
            keep_flac,
            flac,
            name,
            default=source,
            fields={"source": source.name} | rights,
        )
        if not or_sound:
            return keep_song()
        sound_hash = hash_sound(flac)
        if sound := find_same_sound(sound_hash):
            return _sound_kept_before(sound, rights)
        try:
            return keep_song()
        except NoBeats:
            return _keep_as_sound(flac, name, source, sound_hash, rights)


def _sound_kept_before(found: tuple[str, Path], rights: dict[str, Any]) -> Kept:
    name, path = found
    if said := {key: value for key, value in rights.items() if value is not None}:
        edit_sound(name, lambda record: record.model_copy(update=said))
    return Kept(name, path, new=False, is_sound=True)


def _keep_as_sound(
    flac: Path,
    name: str | None,
    source: Path,
    sound_hash: str,
    rights: dict[str, Any],
) -> Kept:
    if read_sound(flac) > LONGEST_SOUND_TRACK_SECONDS:
        raise UserError(
            f"{source.name} is longer than {LONGEST_SOUND_TRACK_SECONDS // 60} "
            "minutes, the most that fits in a sound. Fix: give a shorter recording"
        )
    with locked(sounds.lock):
        if found := find_same_sound(sound_hash):
            return _sound_kept_before(found, rights)
        name = sounds.free_name(name, source)
        record = SoundRecord(source="added", sound_hash=sound_hash, **rights)
        path = store_sound(name, record, partial(to_wav, flac))
    return Kept(name, path, new=True, is_sound=True)


def keep_flac(
    flac: Path,
    name: str | None,
    *,
    default: Path,
    fields: dict[str, Any],
    propose: bool = True,
) -> Kept:
    sound = hash_sound(flac)
    if found := find_kept(sound):
        return found
    if name is not None:
        songs.refuse_taken(name)
    samples = decode_song(flac)
    facts = song_facts(samples)
    proposals = Proposals(proposed=[], checked=[])
    if propose:
        proposals = propose_cuts(samples, facts.beats, heard_whole_song(flac))
    with locked(songs.lock):
        if found := find_kept(sound):
            return found
        name = songs.free_name(name, default)
        record = KeptSong(
            added=datetime.now().astimezone(),
            sound_hash=sound,
            **facts._asdict(),
            **proposals.model_dump(),
            **fields,
        )
        target = songs.folder / f"{name}.flac"
        write_with_record(target, record, lambda to: os.replace(flac, to))
    return Kept(name, target, new=True)


def _span(start: Seconds, end: Seconds, length: Seconds) -> Cut:
    if start >= end:
        raise UserError(f"A cut must start before its end ({start:g}-{end:g}).")
    if start < 0 or end > length + 0.01:
        raise UserError(
            f"The cut {start:g}-{end:g} s is outside the song, which is {length:.2f} s long."
        )
    return Cut(start=start, end=min(end, length), reason=ASKED)


def cuts_to_make(
    cuts: list[Span], keep_part: Span | None, length: Seconds
) -> list[Cut]:
    asked = [_span(start, end, length) for start, end in cuts]
    if keep_part:
        kept = _span(*keep_part, length)
        asked += [
            Cut(start=a, end=b, reason=ASKED)
            for a, b in ((0, kept.start), (kept.end, length))
            if a < b
        ]
    return [c for c in merged(asked) if c.end > c.start]


def lyrics_after_cuts(lyrics: Lyrics, cuts: list[Cut]) -> Lyrics:
    def moved(line: LyricLine) -> LyricLine | None:
        if any(c.start < line.end and line.start < c.end for c in cuts):
            return None
        earlier = sum(c.end - c.start for c in cuts if c.end <= line.start)
        return line.model_copy(
            update={
                "start": line.start - earlier,
                "end": line.end - earlier,
                "words": [
                    word.model_copy(update={"start": word.start - earlier})
                    for word in line.words
                ],
            }
        )

    kept = [line for line in map(moved, lyrics.lines) if line]
    return lyrics.model_copy(update={"lines": kept})


def kept_parts(cuts: list[Cut], length: Seconds) -> list[Span]:
    edges = [
        0,
        *(_at_end(t, length) for c in cuts for t in (c.start, c.end)),
        length,
    ]
    return [
        (start, end)
        for start, end in zip(edges[::2], edges[1::2], strict=True)
        if start < end
    ]


def _at_end(time: Seconds, length: Seconds) -> Seconds:
    return length if time >= length - ROUNDED_HALF_STEP else time


def cut_filter(cuts: list[Cut], length: Seconds) -> str:
    parts = kept_parts(cuts, length)
    names = "".join(f"[p{n}]" for n in range(len(parts)))
    splits = f"[0:a:0]asplit={len(parts)}" + "".join(
        f"[s{n}]" for n in range(len(parts))
    )
    trims = [
        f"[s{n}]atrim=start={start}{'' if end >= length else f':end={end}'},"
        f"asetpts=PTS-STARTPTS[p{n}]"
        for n, (start, end) in enumerate(parts)
    ]
    joined = f"{names}concat=n={len(parts)}:v=0:a=1[out]"
    return ";".join([splits, *trims, joined])


def _full_song_of(name: str, record: KeptSong) -> tuple[str, Path, KeptSong]:
    found = record.cut_from_hash and find_kept(record.cut_from_hash)
    if not found:
        raise UserError(
            f"The full song that {name} was cut from ({record.cut_from}) is gone. "
            "Fix: pmag song <file> again, then cut"
        )
    return found.name, found.path, read_kept(found.path)


def cut(
    name: str, cuts: list[Span], keep_part: Span | None, new_name: str | None
) -> Kept:
    songs.refuse_linked()
    if new_name is not None:
        songs.check_name(new_name)
    path = songs.check(name)
    record = read_kept(path)
    parent_name, parent, parent_record = name, path, record
    if record.cut_from:
        parent_name, parent, parent_record = _full_song_of(name, record)
    length = parent_record.length
    removed = cuts_to_make(cuts, keep_part, length)
    if not removed:
        raise UserError(
            "There is nothing to cut. Fix: give a part with --cut or --keep"
        )
    removed = merged([*record.cuts, *removed])
    left = length - sum(c.end - c.start for c in removed)
    if left < MIN_CUT_SONG_SECONDS:
        raise UserError(
            f"The cuts leave {left:.2f} s, shorter than a second. Fix: cut less"
        )
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        flac = Path(work).resolve() / "song.flac"
        run_tool(
            *("ffmpeg", "-i", parent, "-filter_complex", cut_filter(removed, length)),
            *("-map", "[out]", "-c:a", "flac"),
            output=flac,
            folder=flac.parent,
            timeout=60 + length,
        )
        made = keep_flac(
            flac,
            new_name,
            default=Path(f"{parent_name}_cut"),
            fields=record.model_dump(include=INHERITED)
            | {
                "cut_from": parent_name,
                "cut_from_hash": parent_record.sound_hash,
                "cuts": removed,
                "lyrics": parent_record.lyrics
                and lyrics_after_cuts(parent_record.lyrics, removed),
            },
            propose=False,
        )
    if made.name in (name, parent_name):
        raise UserError("Nothing changed: the cut leaves the song as it was.")
    _retag_reused(made, record.from_reference)
    return made


def _retag_reused(made: Kept, reference: str | None) -> None:
    if reference and not made.new and not read_kept(made.path).from_reference:
        _tag_reference(made.name, reference)


def withdraw_clearance(name: str) -> None:
    edit_song(name, lambda record: record.model_copy(update={"cleared": False}))


def _loudness(path: Path, length: Seconds) -> float | None:
    found = measured_loudness(
        *("-i", path, "-map", "0:a:0", "-af", LOUDNESS_METER), timeout=60 + length
    )
    return found if found > SILENT_LUFS else None


def _read_songs(
    names: list[str],
) -> tuple[dict[str, Path], dict[str, KeptSong]]:
    paths = {name: songs.check(name) for name in names}
    return paths, {name: read_kept(path) for name, path in paths.items()}


def _sources(
    paths: dict[str, Path], records: dict[str, KeptSong], measured: bool
) -> dict[str, SourceSong]:
    return {
        name: SourceSong(
            path=paths[name],
            sound_hash=record.sound_hash,
            length=record.length,
            beats=record.beats,
            loudness=_loudness(paths[name], record.length) if measured else None,
        )
        for name, record in records.items()
    }


def _keep_blend(
    pieces: list[Piece],
    inputs: list[str | Path],
    graph: str,
    records: dict[str, KeptSong],
    parts: list[JoinedPart],
    new_name: str | None,
    kind: str,
) -> Kept:
    names = list(records)
    fields = joined_rights([records[piece.asked.name] for piece in pieces])
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        flac = Path(work).resolve() / "song.flac"
        run_tool(
            "ffmpeg",
            *inputs,
            *("-filter_complex", graph),
            *("-map", "[out]", "-ar", str(JOIN_RATE), "-c:a", "flac"),
            output=flac,
            folder=flac.parent,
            timeout=60 + sum(piece.source.length for piece in pieces),
        )
        made = keep_flac(
            flac,
            new_name,
            default=Path(f"{names[0]}_{kind}"),
            fields=fields | {"joined": parts},
            propose=False,
        )
    if made.name in names:
        raise UserError(
            f"Nothing changed: the {kind} gives a song that is already kept."
        )
    _retag_reused(made, fields["from_reference"])
    if not made.new and fields["cleared"] is False:
        withdraw_clearance(made.name)
    return made


def join_songs(
    texts: list[str], *, fade_beats: float, match_level: bool, new_name: str | None
) -> Kept:
    songs.refuse_linked()
    if new_name is not None:
        songs.check_name(new_name)
    asked = [read_part(text) for text in texts]
    if len(asked) < 2:
        raise UserError("A join takes at least two parts. Fix: give one more")
    names = list(dict.fromkeys(part.name for part in asked))
    paths, records = _read_songs(names)
    sources = _sources(paths, records, match_level and len(names) > 1)
    plan = plan_join(asked, sources, fade_beats)
    inputs = [arg for piece in plan.pieces for arg in ("-i", piece.source.path)]
    return _keep_blend(
        plan.pieces, inputs, join_filter(plan), records, plan.parts, new_name, "join"
    )


class Mixed(NamedTuple):
    kept: Kept
    tempo: float
    levels: list[dict[str, float]]
    checks: list[dict[str, Any]]
    warnings: list[str]


def _timed_words(lyrics: Lyrics | None) -> TimedWords | None:
    if lyrics is None or any(not line.words for line in lyrics.lines):
        return None
    return [
        (word.start, end, word.text)
        for line in lyrics.lines
        for word, end in zip(
            line.words,
            [*(word.start for word in line.words[1:]), line.end],
            strict=True,
        )
    ]


def original_songs(record: KeptSong) -> frozenset[str]:
    made_of = [part.sound_hash for part in record.joined]
    if record.cut_from_hash:
        made_of = [record.cut_from_hash]
    if not made_of:
        return frozenset({record.sound_hash})
    found = frozenset[str]()
    for sound_hash in set(made_of):
        kept = find_kept(sound_hash)
        found |= original_songs(read_kept(kept.path)) if kept else {sound_hash}
    return found


def _songs_to_split(
    paths: dict[str, Path], records: dict[str, KeptSong]
) -> dict[str, SongSound]:
    return {
        name: SongSound(paths[name], record.sound_hash, original_songs(record))
        for name, record in records.items()
    }


def mix_songs(
    text: str,
    *,
    new_name: str | None,
    limits: CheckSettings,
    folder: Folder | None,
    health: HealthSettings,
) -> Mixed:
    songs.refuse_linked()
    if new_name is not None:
        songs.check_name(new_name)
    asked = read_mix(text)
    names = list(dict.fromkeys(layer.song for layer in asked.layers))
    paths, records = _read_songs(names)
    mix = plan_mix(asked, _sources(paths, records, len(names) > 1))
    with TemporaryDirectory(dir=songs.folder, prefix="work-") as work:
        if wanted := wanted_stems(mix):
            found = split(folder, wanted, _songs_to_split(paths, records), health)
            mix = with_stems(mix, found, Path(work).resolve())
        made = _keep_blend(
            [layer.piece for layer in mix.layers],
            input_args(mix),
            mix_filter(mix),
            records,
            mix.parts,
            new_name,
            "mix",
        )
    words = {name: _timed_words(record.lyrics) for name, record in records.items()}
    checks, warnings = mix_checks(mix, read_kept(made.path).beats, words, limits)
    levels = mix_levels(mix, decode_song(made.path))
    return Mixed(made, round(60 / mix.beat, 2), levels, checks, warnings)


def over_songs(
    voice: str,
    band: str,
    *,
    bars: int,
    semitones: int | None,
    voice_span: Span | None,
    band_span: Span | None,
    most: int,
    least_fit: float,
    folder: Folder | None,
    health: HealthSettings,
) -> dict[str, Any]:
    songs.refuse_linked()
    paths, records = _read_songs(list(dict.fromkeys((voice, band))))
    sounds = _songs_to_split(paths, records)
    for name, record in records.items():
        if len(record.downbeats) < 2:
            raise UserError(f"{name} has no bars. Fix: choose another song")
    voice_song, band_song = (
        OverSong(name, sounds[name], records[name].beats, records[name].downbeats)
        for name in (voice, band)
    )
    return find_places(
        folder,
        voice_song,
        band_song,
        bars=bars,
        semitones=semitones,
        voice_span=voice_span,
        band_span=band_span,
        most=most,
        least_fit=least_fit,
        limits=health,
    )


def match_songs(
    name: str,
    other: str | None,
    *,
    beats: int,
    semitones: int,
    leave: Span | None,
    enter: Span | None,
    most: int,
) -> dict[str, Any]:
    songs.refuse_linked()
    other = other or name
    same = other == name
    paths = {each: songs.check(each) for each in (name, other)}
    records = {each: read_kept(path) for each, path in paths.items()}
    for each, record in records.items():
        if len(record.beats) < 2:
            raise UserError(f"{each} has no beats. Fix: choose another song")
    beats_of = {each: record.beats for each, record in records.items()}
    if not same:
        beats_of[name], beats_of[other] = on_one_beat_length(
            records[name].beats, records[other].beats
        )
    heard = {
        each: hear(decode_song(paths[each]), beats_of[each], record.downbeats)
        for each, record in records.items()
    }
    gain = 0.0
    if not same:
        gain = gain_to(*(_loudness(paths[n], records[n].length) for n in (name, other)))
    leaving = _join_periods(name, records[name], heard[name], leaving=True)
    entering = _join_periods(other, records[other], heard[other], leaving=False)
    joinable = ~np.isnan(leaving)[:, None] & ~np.isnan(entering)[None, :]
    if not same and joinable.any():
        close = ~too_far(fold_to_same_tempo(entering[None, :] / leaving[:, None]))
        if not (joinable & close).any():
            refuse_far_tempo(
                name, _usual_period(leaving), other, _usual_period(entering)
            )
        joinable &= close
    places = best_places(
        heard[name],
        heard[other],
        reach=beats,
        semitones=semitones,
        same_song=same,
        other_gain_db=gain,
        leave=leave,
        enter=enter,
        joinable=joinable,
        most=most,
    )
    stretch = 1.0
    if not same and places:
        best = places[0]
        stretch = stretch_to(
            leaving[downbeat_times(heard[name]) == best.leave][0],
            entering[downbeat_times(heard[other]) == best.enter][0],
        )
    elif not same and joinable.any():
        stretch = stretch_to(_usual_period(leaving), _usual_period(entering))
    shift, alike = (0, 1.0) if same else key_between(heard[name], heard[other])
    return {
        "song": name,
        "other": other,
        "tempo": records[name].tempo,
        "other_tempo": records[other].tempo,
        "tempo_change": percent_change(stretch),
        "key": {"semitones": shift, "alike": alike},
        "places": [place._asdict() for place in places],
    }


def _join_periods(
    name: str, record: KeptSong, heard: Heard, *, leaving: bool
) -> np.ndarray:
    def period(time: Seconds) -> float:
        start, end = (0, time) if leaving else (time, record.length)
        try:
            line = line_near(name, record.beats, start, end, time)
        except UserError:
            return np.nan
        moved = abs(line.nearest(time, record.length) - time)
        return np.nan if moved > MOST_SNAP_SECONDS else line.period

    return np.array([period(float(time)) for time in downbeat_times(heard)])


def _usual_period(periods: np.ndarray) -> Seconds:
    return float(np.nanmedian(periods))


def take_cut(
    folder: Folder, cuts: list[Span], keep_part: Span | None, new_name: str | None
) -> Kept:
    found = placed(folder)
    if not found:
        raise UserError(
            "There is no song in the project to cut. Fix: pmag song <file> first"
        )
    made = cut(found.name, cuts, keep_part, new_name)
    place_kept(folder, made.path, made.name)
    return made


def take(folder: Folder, source: Path, name: str | None) -> Kept:
    kept = keep(song_source(folder, source), name)
    place_kept(folder, kept.path, kept.name)
    return kept


def take_reference(
    folder: Folder, source: Path, reference: str, name: str | None
) -> Kept:
    kept = keep(source, name)
    _tag_reference(kept.name, reference)
    place_kept(folder, kept.path, kept.name)
    return kept


def _tag_reference(name: str, reference: str) -> None:
    edit_song(
        name, lambda record: record.model_copy(update={"from_reference": reference})
    )


def place_kept(folder: Folder, path: Path, name: str) -> None:
    place_song(folder, path, name, read_kept(path).from_reference)


def take_kept(folder: Folder, name: str) -> None:
    songs.refuse_linked()
    path = songs.path(name)
    if path is None:
        raise UserError(
            f"There is no song called {name}. Fix: choose from "
            f"{', '.join(songs.names()) or 'none yet'} (pmag songs), or pmag song <file>"
        )
    place_kept(folder, path, name)


def placed(folder: Folder) -> PlacedSong | None:
    source = load_source(folder)
    path = source and songs.path(source.kept)
    if not source or not path:
        return None
    try:
        record = read_kept(path)
    except UserError:
        return None
    if hash_of(path) != source.file_hash:
        return None
    return PlacedSong(source.kept, record)


def known_beats(folder: Folder) -> BeatTimes | None:
    found = placed(folder)
    return (found.record.beats, found.record.downbeats) if found else None


def placed_facts(folder: Folder) -> dict[str, Any] | None:
    found = placed(folder)
    if not found:
        return None
    shown = found.record.model_dump(
        include={"proposed", "checked", "cut_from", "cuts", "from_reference"}
    )
    return (
        {"name": found.name}
        | said_facts(found.record)
        | shown
        | {"lyrics": _placed_lyrics(folder, found.record)}
    )


def _placed_lyrics(folder: Folder, record: KeptSong) -> list[dict[str, Any]] | None:
    if not record.lyrics:
        return None
    settings = project_settings(folder)
    song = settings.song
    beats = Beats.of(load_song(folder), song, 1).times
    end = song.reel_start + settings.length
    return [_placed_line(line, song, beats, end) for line in record.lyrics.lines]


def _placed_line(
    line: LyricLine, song: SongSettings, beats: list[Seconds], reel_end: Seconds
) -> dict[str, Any]:
    heard = line.end > song.start and line.start < reel_end
    shown = line.model_dump(exclude=None if heard else {"words"})
    at = line.start - song.reel_start
    if line.start < song.start:
        return shown | {"at": None, "beat": None}
    beat = bisect_right(beats, at) - 1
    return shown | {"at": round(at, 3), "beat": beat if beat >= 0 else None}


def said_facts(record: KeptSong) -> dict[str, Any]:
    return record.model_dump(include={"licence", "credit", "cleared"})


def set_song(
    name: str,
    *,
    licence: str | None,
    credit: str | None,
    cleared: bool | None,
) -> KeptSong:
    refuse_claude(
        "Only the user says where a song may be used and whether it may be posted. "
        f"Fix: ask them to run pmag songs set {name} --cleared in their own terminal."
    )
    said = {"licence": licence, "credit": credit, "cleared": cleared}
    return edit_song(
        name,
        lambda record: record.model_copy(
            update={key: value for key, value in said.items() if value is not None}
        ),
    )


def edit_song(name: str, change: Callable[[KeptSong], KeptSong]) -> KeptSong:
    songs.refuse_linked()
    with locked(songs.lock):
        path = songs.check(name)
        changed = change(read_kept(path))
        changed.save(record_file(path))
    return changed


class Removed(NamedTuple):
    files: list[str]
    cut_copies: list[str]
    left: list[str]


def remove_song(name: str) -> Removed:
    songs.check_name(name)
    refuse_claude(
        "Only the user removes a song, because every project shares the library. "
        f"Fix: {ask_user_to(f'songs remove {name}')}."
    )
    songs.refuse_linked()
    with locked(songs.lock):
        path = songs.path(name)
        if path is None:
            raise UserError(
                f"There is no song called {name}. Fix: choose from "
                f"{', '.join(songs.names()) or 'none yet'} (pmag songs)"
            )
        if not (path.is_symlink() or path.is_file()):
            raise UserError(
                f"{path.name} is not a file. Fix: move it out of "
                "~/.pocketmagpie/songs yourself"
            )
        rows = songs.entries()
        sound_hash = next((kept.sound_hash for n, _, kept in rows if n == name), None)
        cut_copies = [
            other
            for other, _, record in rows
            if other != name
            and (
                record.cut_from == name
                or (sound_hash and record.cut_from_hash == sound_hash)
            )
        ]
        record = plain_record(path)
        files = [path.name] + ([record.name] if record else [])
        left = [record_file(path).name] if odd_record(path) else []
        path.unlink()
        if record:
            record.unlink()
    return Removed(files, cut_copies, left)


def describe_song(
    name: str,
    tags: list[str],
    description: str | None,
    *,
    clear_tags: bool,
    title: str | None = None,
) -> KeptSong:
    if title is not None:
        title = checked_text(title, MOST_TITLE_LENGTH, "A name", minimum=1)

    def change(record: KeptSong) -> KeptSong:
        changed = described(record, tags, description, clear_tags=clear_tags)
        return changed if title is None else changed.model_copy(update={"title": title})

    return edit_song(name, change)


def listen_to_song(name: str, *, again: bool) -> KeptSong:
    songs.refuse_linked()
    path = songs.check(name)
    return listened(path, read_kept(path), partial(edit_song, name), again=again)


def song_row(name: str, record: KeptSong) -> dict[str, Any]:
    return {
        "name": name,
        "title": record.title,
        "source": record.source,
        "length": record.length,
        "tempo": record.tempo,
        "bars": len(record.bands.split()),
        "bands": record.bands,
        "licence": record.licence,
        "credit": record.credit,
        "cleared": record.cleared,
        "tags": record.tags,
        "description": record.description,
        "heard": record.heard,
        "cut_from": record.cut_from,
        "joined_from": list(dict.fromkeys(part.song for part in record.joined)),
        "from_reference": record.from_reference,
    }


def list_songs() -> list[dict[str, Any]]:
    return [song_row(name, record) for name, _, record in songs.entries()]
