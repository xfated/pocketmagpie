from itertools import chain, zip_longest
from typing import NamedTuple, get_args

from pydantic import Field

from pocketmagpie.analyse import (
    Look,
    RoughStretch,
    analysed,
    load_scores_of_each_second,
    load_shots,
    rough_stretches,
)
from pocketmagpie.assemble import Part
from pocketmagpie.beat_cuts import falls_between_beats, reel_beats
from pocketmagpie.lyrics import lyrics_of_placed_song
from pocketmagpie.moments import saved_moments
from pocketmagpie.notes import brief, clip_file, saved_notes
from pocketmagpie.picks import ClipRows, clip_rows
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import kept_clips, proxy_path
from pocketmagpie.scan import File
from pocketmagpie.sheets import frame_sheet, stills_needed
from pocketmagpie.song import Band, analysis_of_placed_song
from pocketmagpie.song_changes import reel_changes
from pocketmagpie.songs import LyricLine, Lyrics
from pocketmagpie.sound.onsets import reel_onsets
from pocketmagpie.state import (
    Folder,
    HighlightsSettings,
    Seconds,
    State,
    UserError,
    Word,
    folder_settings,
)
from pocketmagpie.watch import ClipNotes, saved_parts

FOR_THE_TOOLS_NOT_THE_STORY = {"actor", "at", "director", "one_pass", "paths"}
ROUGH_STRETCHES_TOLD = 3
ROUGH_DESCRIPTION = (
    "Dark, blurred or shaky stretches. The pictures say whether they add something or "
    "are mistakes."
)


class Seen(State):
    start: Seconds
    end: Seconds
    what: str
    camera: str


class MomentSeen(State):
    start: Seconds
    end: Seconds
    what: str


DONT_USE_DESCRIPTION = (
    "Seconds that the owner doesn't want in this video. Never plan them."
)


class ClipHighlights(State):
    clip: str
    kind: str
    seconds: Seconds | None
    file: str
    times: list[Seconds]
    must_use: bool = Field(False, description="The owner ticked it.")
    dont_use: list[Part] = Field([], description=DONT_USE_DESCRIPTION)
    note: str | None = None
    moments: list[MomentSeen] = Field([])
    seen: list[Seen] = Field(
        [], description="What the small video model wrote. The pictures are right."
    )
    rough: list[RoughStretch] = Field([], description=ROUGH_DESCRIPTION)


class LeftOut(State):
    clip: str
    must_use: bool = Field(False, description="The owner ticked it.")
    dont_use: list[Part] = Field([], description=DONT_USE_DESCRIPTION)
    what: str | None = None
    rough: list[RoughStretch] = Field([], description=ROUGH_DESCRIPTION)


class Change(State):
    at: Seconds
    louder: float = Field(description="In dB. Below 0 it gets quieter.")
    low: float
    high: float


class Bar(State):
    start: Seconds
    loudness: float = Field(description="1 is the loudest bar of the video.")
    band: str


class Hit(State):
    at: Seconds
    strength: float = Field(description="In dB. A bigger number stands out more.")
    band: Band
    between_beats: bool = Field(
        description="A cut there feels early; an accent inside a shot fits."
    )


class SongHighlights(State):
    ends_at: Seconds
    beats: list[Seconds] = Field(description="The song's even count, heard or not.")
    hits: list[Hit] = Field(
        description="The drum hits and other sudden sounds that are really heard, on a "
        "beat or between two."
    )
    bars: list[Bar]
    changes: list[Change]
    lyrics: list[LyricLine] | None = Field(
        None,
        description="The lines sung or spoken in the video, in seconds of the video. "
        "`text` is the whole line, `words` only what the video plays of it. A model "
        "wrote them down from the music, so words can be wrong. An empty list means "
        "none were found. null means not known, and `no_lyrics` says why.",
    )
    no_lyrics: str | None = Field(None, description="Why `lyrics` is null.")


class Highlights(State):
    length: Seconds
    brief: dict[str, str | list[str]]
    song: SongHighlights | None
    clips: list[ClipHighlights]
    left_out: list[LeftOut] = Field(
        [],
        description="Clips not shown, to keep the pictures few. Any of them can be "
        "asked for by name.",
    )
    unreadable: list[str] = Field(
        [], description="Clips left out because they have no small copy yet."
    )


def _chosen_clips(folder: Folder, names: list[str]) -> list[File]:
    if names:
        return [clip_file(folder, name) for name in dict.fromkeys(names)]
    rows = clip_rows(folder)
    return [
        file
        for file in kept_clips(folder)
        if file.video and _may_be_planned(rows[file.id])
    ]


def _may_be_planned(rows: ClipRows) -> bool:
    if all(scene.dont_use for scene in rows.scenes):
        return False
    return rows.pick.ticked or not rows.pick.in_cut


def _refuse_too_many_names(files: list[File], most: int) -> None:
    if len(files) > most:
        raise UserError(
            f"{len(files)} clips are too many to plan from at once. Fix: name at most "
            f"{most}"
        )


def _still_count(length: Seconds, settings: HighlightsSettings) -> int:
    wanted = stills_needed(0, length, settings.gap)
    return min(max(wanted, settings.fewest_stills), settings.most_stills)


class Known(NamedTuple):
    ticked: set[str]
    dont_use: dict[str, list[Part]]
    notes: dict[str, str]
    moments: dict[str, list[MomentSeen]]
    seen: dict[str, list[Seen]]
    rough: dict[str, list[RoughStretch]]


def _known(folder: Folder, files: list[File]) -> Known:
    moments: dict[str, list[MomentSeen]] = {}
    for each in saved_moments(folder):
        found = MomentSeen(start=each.start, end=each.end, what=each.text)
        moments.setdefault(each.file, []).append(found)
    seen = {
        clip: [
            Seen(
                start=part.start,
                end=part.end,
                what=part.notes.action_arc,
                camera=part.notes.camera,
            )
            for part in parts
            if isinstance(part.notes, ClipNotes)
        ]
        for clip, parts in saved_parts(folder, files).items()
    }
    notes = {file: note.text for file, note in saved_notes(folder).items()}
    picks = {file: rows.pick for file, rows in clip_rows(folder).items()}
    ticked = {file for file, row in picks.items() if row.by == "you" and row.ticked}
    dont_use = {file: row.dont_use for file, row in picks.items()}
    rough = {}
    if analysed(folder):
        settings = folder_settings(folder).highlights
        scores = load_scores_of_each_second(folder)
        shots = load_shots(folder)
        rough = {
            file.id: rough_stretches(shots, scores, file, settings) for file in files
        }
    return Known(ticked, dont_use, notes, moments, seen, rough)


def _length(stretch: RoughStretch) -> Seconds:
    return stretch.end - stretch.start


def _longest_first(
    files: list[File], rough: dict[str, list[RoughStretch]], look: Look
) -> list[str]:
    longest = {
        file.id: max(
            (_length(each) for each in rough.get(file.id, []) if each.look == look),
            default=0,
        )
        for file in files
    }
    having = [file for file, length in longest.items() if length]
    return sorted(having, key=lambda file: -longest[file])


def _rough_in_turn(
    files: list[File], rough: dict[str, list[RoughStretch]], most: int
) -> list[str]:
    queues = [_longest_first(files, rough, look) for look in get_args(Look)]
    turns = chain.from_iterable(zip_longest(*queues))
    return list(dict.fromkeys(filter(None, turns)))[:most]


def _told(stretches: list[RoughStretch]) -> list[RoughStretch]:
    longest = sorted(stretches, key=_length, reverse=True)[:ROUGH_STRETCHES_TOLD]
    return sorted(longest, key=lambda each: each.start)


def _best_clips(
    folder: Folder, files: list[File], known: Known, most: int
) -> list[File]:
    shots = load_shots(folder).shots if analysed(folder) else []
    best_first = list(dict.fromkeys(shot.file for shot in shots))
    rank = {file: place for place, file in enumerate(best_first)}
    ranked = sorted(
        files,
        key=lambda file: (
            file.id not in known.ticked,
            file.id not in known.moments,
            rank.get(file.id, len(rank)),
        ),
    )
    marked = known.ticked | known.moments.keys()
    rest = [file for file in ranked if file.id not in marked]
    rough_clips = folder_settings(folder).highlights.rough_clips
    order = [file.id for file in ranked if file.id in marked]
    order += _rough_in_turn(rest, known.rough, rough_clips)
    order += [file.id for file in rest]
    best = list(dict.fromkeys(order))[:most]
    return [file for file in files if file.id in best]


def _left_out(file: File, known: Known) -> LeftOut:
    assert file.clip
    said = [known.notes.get(file.id)]
    said += [moment.what for moment in known.moments.get(file.id, [])]
    said += [seen.what for seen in known.seen.get(file.clip, [])]
    return LeftOut(
        clip=file.clip,
        must_use=file.id in known.ticked,
        dont_use=known.dont_use.get(file.id, []),
        what=next(filter(None, said), None),
        rough=_told(known.rough.get(file.id, [])),
    )


def _clip_highlights(folder: Folder, file: File, known: Known) -> ClipHighlights:
    assert file.clip and file.video
    is_photo = file.kind == "photo"
    settings = folder_settings(folder).highlights
    count = 1 if is_photo else _still_count(file.video.duration, settings)
    sheet = frame_sheet(
        folder, file.clip, start=0, end=None, count=count, counts_as_checked=False
    )
    return ClipHighlights(
        clip=file.clip,
        kind=file.kind,
        seconds=None if is_photo else round(sheet.length, 2),
        file=sheet.file,
        times=[round(time, 2) for time in sheet.times],
        must_use=file.id in known.ticked,
        dont_use=known.dont_use.get(file.id, []),
        note=known.notes.get(file.id),
        moments=known.moments.get(file.id, []),
        seen=known.seen.get(file.clip, []),
        rough=_told(known.rough.get(file.id, [])),
    )


def _song_highlights(folder: Folder) -> SongHighlights | None:
    song = analysis_of_placed_song(folder)
    if song is None:
        return None
    project = project_settings(folder)
    first, zero = project.song.start, project.song.reel_start
    last = max(first, min(song.duration, zero + project.length))

    def is_heard(time: Seconds) -> bool:
        return first <= time < last

    def is_partly_heard(start: Seconds, end: Seconds) -> bool:
        return end > first and max(start, first) < last

    def in_the_video(time: Seconds) -> Seconds:
        return round(time - zero, 2)

    bars = [bar for bar in song.bars if is_partly_heard(bar.start, bar.end)]
    loudest = max((bar.energy for bar in bars), default=0) or 1

    def heard_lines(lyrics: Lyrics) -> list[LyricLine]:
        lines = []
        for line in lyrics.lines:
            words = [
                Word(start=in_the_video(word.start), text=word.text)
                for word in line.words
                if is_heard(word.start)
            ]
            all_words_cut = bool(line.words) and not words
            if is_partly_heard(line.start, line.end) and not all_words_cut:
                lines.append(
                    LyricLine(
                        start=in_the_video(max(line.start, first)),
                        end=in_the_video(min(line.end, last)),
                        text=line.text,
                        words=words,
                    )
                )
        return lines

    every_beat = reel_beats(song, project.song)
    lines, no_lyrics = None, None
    try:
        lines = heard_lines(lyrics_of_placed_song(folder))
    except UserError as error:
        no_lyrics = str(error)
    return SongHighlights(
        ends_at=in_the_video(last),
        beats=[in_the_video(beat) for beat in song.beats if is_heard(beat)],
        hits=[
            Hit(
                at=each.at,
                strength=each.strength,
                band=each.band,
                between_beats=falls_between_beats(each.at, every_beat),
            )
            for each in reel_onsets(folder, project.song)
            if each.at <= in_the_video(last)
        ],
        bars=[
            Bar(
                start=in_the_video(max(bar.start, first)),
                loudness=round(bar.energy / loudest, 2),
                band=bar.band,
            )
            for bar in bars
        ],
        changes=[
            Change(
                at=in_the_video(each.at),
                louder=each.level,
                low=each.low,
                high=each.high,
            )
            for each in reel_changes(folder)
            if is_heard(each.at)
        ],
        lyrics=lines,
        no_lyrics=no_lyrics,
    )


def highlights(folder: Folder, names: list[str]) -> Highlights:
    files = _chosen_clips(folder, names)
    readable = [file for file in files if names or proxy_path(folder, file).exists()]
    most = folder_settings(folder).highlights.most_clips
    if names:
        _refuse_too_many_names(readable, most)
    wishes = brief(folder).model_dump(exclude=FOR_THE_TOOLS_NOT_THE_STORY)
    known = _known(folder, readable)
    chosen = _best_clips(folder, readable, known, most)
    return Highlights(
        length=project_settings(folder).length,
        brief={name: value for name, value in wishes.items() if value},
        song=_song_highlights(folder),
        clips=[_clip_highlights(folder, file, known) for file in chosen],
        left_out=[_left_out(file, known) for file in readable if file not in chosen],
        unreadable=[file.clip for file in files if file.clip and file not in readable],
    )
