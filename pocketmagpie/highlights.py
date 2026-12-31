from functools import partial
from operator import not_
from textwrap import shorten
from typing import NamedTuple

from pydantic import Field

from pocketmagpie.analyse import (
    CLIPS_READ_AT_ONCE,
    RoughStretch,
    analysed,
    load_scores_of_each_second,
    load_shots,
    measured_length,
    rough_stretches,
)
from pocketmagpie.assemble import Part
from pocketmagpie.beat_cuts import falls_between_beats, reel_beats
from pocketmagpie.lyrics import lyrics_of_placed_song
from pocketmagpie.moments import saved_moments
from pocketmagpie.notes import brief, clip_file, saved_notes
from pocketmagpie.picks import clip_rows, pick_rows
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import kept_clips, proxy_path
from pocketmagpie.scan import File
from pocketmagpie.sheets import (
    ClipStrip,
    StripSheet,
    frame_sheet,
    large_sheet_tokens,
    stills_needed,
    strip_layout,
    strip_sheets,
)
from pocketmagpie.song import Band, analysis_of_placed_song
from pocketmagpie.song_changes import reel_changes
from pocketmagpie.songs import LyricLine, Lyrics
from pocketmagpie.sound.onsets import reel_onsets
from pocketmagpie.state import (
    Director,
    Folder,
    HighlightsSettings,
    Seconds,
    State,
    UserError,
    Word,
    folder_settings,
)
from pocketmagpie.tools import ToolError, run_at_once, stream_values
from pocketmagpie.watch import ClipNotes, saved_parts

FOR_THE_TOOLS_NOT_THE_STORY = {
    "actor",
    "at",
    "director",
    "from_page",
    "one_pass",
    "paths",
    "waiting",
}
ROUGH_STRETCHES_TOLD = 3
FIRST_WORDS_SEEN_CHARACTERS = 120
JUST_OUTSIDE_SECONDS = 0.1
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


class ClipInShort(State):
    clip: str
    kind: str
    seconds: Seconds | None = Field(None, exclude_if=not_)
    sheet: int = Field(description="Which of `sheets` shows it, from 1.")
    must_use: bool = Field(False, exclude_if=not_, description="The owner ticked it.")
    dont_use: list[Part] = Field([], exclude_if=not_, description=DONT_USE_DESCRIPTION)
    note: str | None = Field(None, exclude_if=not_)
    moments: list[MomentSeen] = Field([], exclude_if=not_)
    what: str | None = Field(
        None,
        exclude_if=not_,
        description="The start of what the small video model saw first.",
    )
    rough: list[RoughStretch] = Field(
        [], exclude_if=not_, description=ROUGH_DESCRIPTION
    )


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
    brief: dict[str, str | bool | list[str]]
    song: SongHighlights | None
    clips: list[ClipHighlights]
    in_short: list[ClipInShort] = Field(
        [],
        exclude_if=not_,
        description="Every clip, when there are too many for a large picture each. "
        "Name any of them, as many as you like, for their large pictures.",
    )
    unreadable: list[str] = Field(
        [],
        description="Clips that nobody can see yet, because their small copy is missing "
        "or, among the small stills, can't be opened. Not a judgement of them.",
    )
    sheets: list[str] = Field(
        [],
        exclude_if=not_,
        description="Pictures with a few small stills of every clip in `in_short`, "
        "with the clip's name and the second above each.",
    )


def _chosen_clips(folder: Folder, names: list[str]) -> list[File]:
    if names:
        return [clip_file(folder, name) for name in dict.fromkeys(names)]
    rows = clip_rows(folder)
    return [
        file
        for file in kept_clips(folder)
        if file.video and not rows[file.id].nothing_left
    ]


def _as_long_as_its_small_copy(folder: Folder, file: File) -> File:
    assert file.video
    if file.kind == "photo":
        return file
    held = measured_length(folder, file)
    if held is None:
        try:
            [held] = map(float, stream_values(proxy_path(folder, file), "duration"))
        except ToolError:
            return file
    video = file.video.model_copy(update={"duration": min(file.video.duration, held)})
    return file.model_copy(update={"video": video})


def _still_count(length: Seconds, gap: Seconds, fewest: int, most: int) -> int:
    return min(max(stills_needed(0, length, gap), fewest), most)


class Known(NamedTuple):
    ticked: set[str]
    dont_use: dict[str, list[Part]]
    notes: dict[str, str]
    moments: dict[str, list[MomentSeen]]
    seen: dict[str, list[Seen]]
    rough: dict[str, list[RoughStretch]]
    best_shot: dict[str, Seconds]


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
    picks = pick_rows(folder)
    ticked = {file for file, row in picks.items() if row.by == "you" and row.ticked}
    dont_use = {file: row.dont_use for file, row in picks.items()}
    rough = {}
    best_shot: dict[str, Seconds] = {}
    if analysed(folder):
        settings = folder_settings(folder).highlights
        scores = load_scores_of_each_second(folder)
        shots = load_shots(folder)
        rough = {
            file.id: rough_stretches(shots, scores, file, settings) for file in files
        }
        for shot in shots.shots:
            best_shot.setdefault(shot.file, (shot.in_ + shot.out) / 2)
    return Known(ticked, dont_use, notes, moments, seen, rough, best_shot)


def _length(stretch: RoughStretch) -> Seconds:
    return stretch.end - stretch.start


def _told(stretches: list[RoughStretch]) -> list[RoughStretch]:
    longest = sorted(stretches, key=_length, reverse=True)[:ROUGH_STRETCHES_TOLD]
    return sorted(longest, key=lambda each: each.start)


def _is_unwanted(at: Seconds, unwanted: list[Part]) -> bool:
    return any(start <= at <= end for start, end in unwanted)


def _moved_to_wanted(
    at: Seconds, first: Seconds, last: Seconds, unwanted: list[Part]
) -> Seconds | None:
    if not _is_unwanted(at, unwanted):
        return at
    edges = [
        edge
        for start, end in unwanted
        for edge in (start - JUST_OUTSIDE_SECONDS, end + JUST_OUTSIDE_SECONDS)
    ]
    wanted = [
        edge
        for edge in edges
        if first <= edge <= last and not _is_unwanted(edge, unwanted)
    ]
    return min(wanted, key=lambda edge: abs(edge - at), default=None)


def _small_still_times(file: File, known: Known, count: int) -> list[Seconds]:
    assert file.video
    if file.kind == "photo":
        return [0]
    unwanted = known.dont_use.get(file.id, [])
    slice_seconds = file.video.duration / count
    times = [(number + 0.5) * slice_seconds for number in range(count)]
    worth_showing = [
        (each.start + each.end) / 2 for each in known.moments.get(file.id, [])
    ]
    if file.id in known.best_shot:
        worth_showing.append(known.best_shot[file.id])
    not_replaced = list(range(count))
    for at in dict.fromkeys(worth_showing):
        inside = at < file.video.duration
        if not_replaced and inside and not _is_unwanted(at, unwanted):
            nearest = min(not_replaced, key=lambda number: abs(times[number] - at))
            times[nearest] = at
            not_replaced.remove(nearest)
    moved = [
        _moved_to_wanted(
            at, number * slice_seconds, (number + 1) * slice_seconds, unwanted
        )
        for number, at in enumerate(times)
    ]
    return sorted(at for at in moved if at is not None) or [file.video.duration / 2]


def _short_layout(
    files: list[File], known: Known, settings: HighlightsSettings
) -> list[StripSheet]:
    for most in range(settings.most_small_stills, 0, -1):
        strips = []
        for file in files:
            assert file.clip and file.video
            count = _still_count(
                file.video.duration,
                2 * settings.gap,
                settings.fewest_small_stills,
                most,
            )
            times = _small_still_times(file, known, count)
            strips.append(ClipStrip(file.clip, times))
        layout = strip_layout(strips, files, settings.small_still)
        if sum(sheet.tokens for sheet in layout) <= settings.picture_tokens:
            break
    return layout


def _large_still_count(file: File, settings: HighlightsSettings) -> int:
    assert file.video
    if file.kind == "photo":
        return 1
    return _still_count(
        file.video.duration,
        settings.gap,
        settings.fewest_stills,
        settings.most_stills,
    )


def _clip_in_short(file: File, known: Known, sheet: int) -> ClipInShort:
    assert file.clip and file.video
    seen = known.seen.get(file.clip, [])
    return ClipInShort(
        clip=file.clip,
        kind=file.kind,
        seconds=None if file.kind == "photo" else round(file.video.duration, 2),
        sheet=sheet,
        must_use=file.id in known.ticked,
        dont_use=known.dont_use.get(file.id, []),
        note=known.notes.get(file.id),
        moments=known.moments.get(file.id, []),
        what=shorten(seen[0].what, FIRST_WORDS_SEEN_CHARACTERS, placeholder="…")
        if seen
        else None,
        rough=_told(known.rough.get(file.id, [])),
    )


def _clip_highlights(folder: Folder, file: File, known: Known) -> ClipHighlights:
    assert file.clip and file.video
    is_photo = file.kind == "photo"
    count = _large_still_count(file, folder_settings(folder).highlights)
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
    saved = brief(folder)
    wishes = saved.model_dump(exclude=FOR_THE_TOOLS_NOT_THE_STORY)
    if saved.director is not Director.movie:
        del wishes["story"]
    known = _known(folder, readable)
    settings = folder_settings(folder).highlights
    layout = []
    if not names:
        tokens = sum(
            large_sheet_tokens(file, _large_still_count(file, settings))
            for file in readable
        )
        if tokens > settings.picture_tokens:
            readable = run_at_once(
                [
                    partial(_as_long_as_its_small_copy, folder, each)
                    for each in readable
                ],
                CLIPS_READ_AT_ONCE,
            )
            layout = _short_layout(readable, known, settings)
    drawn = strip_sheets(folder, layout)
    sheet_of = {
        clip: number for number, sheet in enumerate(drawn, 1) for clip in sheet.clips
    }
    large = [] if layout else readable
    clips = [_clip_highlights(folder, file, known) for file in large]
    in_short = [
        _clip_in_short(file, known, sheet_of[file.clip])
        for file in readable
        if file.clip in sheet_of
    ]
    shown = {row.clip for row in clips} | {row.clip for row in in_short}
    return Highlights(
        length=project_settings(folder).length,
        brief={name: value for name, value in wishes.items() if value},
        song=_song_highlights(folder),
        clips=clips,
        in_short=in_short,
        unreadable=[
            file.clip for file in files if file.clip and file.clip not in shown
        ],
        sheets=[sheet.file for sheet in drawn],
    )
