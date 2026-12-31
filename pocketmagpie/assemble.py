import json
import os
import re
from collections.abc import Iterator, Sequence
from datetime import datetime
from functools import partial
from itertools import accumulate, combinations, groupby, pairwise
from math import ceil, floor
from pathlib import Path
from random import Random
from typing import Any, Literal, NamedTuple, get_args

import numpy as np
from pydantic import AwareDatetime, Field

from pocketmagpie import timing
from pocketmagpie.analyse import Shot, analysed, load_shots, seconds_during
from pocketmagpie.collage import Cell, Collage
from pocketmagpie.colour import Gamma, Grade, match, middle
from pocketmagpie.effects import Use
from pocketmagpie.flicker import RemoveFlicker
from pocketmagpie.framing import (
    Box,
    Crop,
    Subject,
    TrackPoint,
    main_subject,
    subject_kind,
    subject_track,
)
from pocketmagpie.insets import Inset
from pocketmagpie.keys import Key
from pocketmagpie.making_of import MakingOf
from pocketmagpie.moves import Use as Moved
from pocketmagpie.presets import presets
from pocketmagpie.project import (
    Pacing,
    ProjectSettings,
    project_settings,
)
from pocketmagpie.proxies import kept_clips, left_out_files
from pocketmagpie.scan import File, Video
from pocketmagpie.song import Band, Song, analyse_song, load_song, song_path, song_step
from pocketmagpie.song_changes import song_changes
from pocketmagpie.songs import known_beats
from pocketmagpie.sound import Decibels, Placed, VoicesKept
from pocketmagpie.sound.levels import Mix
from pocketmagpie.state import (
    OWNER_ACTORS,
    Folder,
    Seconds,
    SongChangesSettings,
    State,
    Step,
    UserError,
    actor,
    file_hash,
    folder_settings,
    frame_at,
    locked,
)
from pocketmagpie.steady import Steadying
from pocketmagpie.timing import Playback, Speed
from pocketmagpie.transitions import Then
from pocketmagpie.zones import Zones

HISTORY = "history.jsonl"
CLAUDE_READ_EDIT = "claude-read-edit.json"
SHORTEST_SECONDS = 0.25
NEAR_SECONDS = 4
TOLERANCE = 1.01  # Between frame rates that are meant to be the same.
REACH_SLOTS = 30
AUTOMATIC_REASON = re.compile(
    r"(?:(?P<first>hero shot|must be in the reel), )?"
    r"(?:(?P<stars>[1-5]) of 5 stars, )?"
    r"quality (?P<quality>\d+\.\d\d), "
    r"(?P<fit>\d+)% fit for a (?P<band>low|mid|high)-energy part"
    r"(?:, 1 of (?P<shots>\d+) shots from this clip)?"
    r"(?P<slow>, slow motion)?"
)
BY_HAND_REASON = "The user chose this moment by hand"
BY_HAND_COMMAND = "by-hand"
SOUND_EDGES = ("sound_before", "sound_after", "sound_fade_in", "sound_fade_out")

type Letter = Literal["a", "b", "c"]
LETTERS: tuple[Letter, ...] = get_args(Letter.__value__)


Part = tuple[Seconds, Seconds]


class Clip(State):
    slot: int
    shot: str
    file: str
    in_: float = Field(alias="in")
    out: float
    speed: Speed = 1
    soft: float | list[Key] = Field(default=0, exclude_if=lambda soft: not soft)
    freeze: bool = False
    reverse: bool = False
    why: str
    pinned: bool = False
    subject: Box | None = None
    track: list[TrackPoint] = Field(default_factory=list)
    crops: dict[str, Crop] = Field(default_factory=dict)
    grade: Grade = Field(default_factory=Grade)
    zones: Zones = Field(default_factory=list)
    making_of: MakingOf | None = None
    gamma: Gamma | None = None
    sound: Decibels | None = None
    clean: Decibels | None = None
    low_cut: float | None = None
    voices: VoicesKept | None = Field(
        default=None, exclude_if=lambda kept: kept is None
    )
    sound_before: Seconds | None = None
    sound_after: Seconds | None = None
    sound_fade_in: Seconds | None = None
    sound_fade_out: Seconds | None = None
    steady: Steadying | None = None
    remove_flicker: RemoveFlicker = Field(
        default="auto", exclude_if=lambda chosen: chosen == "auto"
    )
    then: Then = Field(default_factory=Then)
    moves: list[Moved] = Field(default_factory=list)
    by_hand: bool = Field(default=False, exclude_if=lambda by_hand: not by_hand)

    @property
    def playback(self) -> Playback:
        return Playback(self.speed, self.reverse, self.freeze)

    @property
    def length(self) -> float:
        return timing.reel_time(self.speed, self.out - self.in_)


def footage_span(clip: Clip | Inset | Cell) -> tuple[float, float]:
    if clip.freeze:
        return clip.in_, clip.in_
    return clip.in_, clip.out


def footage_runs_on(before: Clip, after: Clip) -> bool:
    return (
        before.file == after.file
        and not (before.reverse or after.reverse)
        and abs(after.in_ - footage_span(before)[1]) <= 1e-3
    )


def heard_footage(clip: Clip) -> tuple[float, float]:
    start, end = footage_span(clip)
    before = timing.clip_time(clip.speed, clip.sound_before or 0)
    after = timing.clip_time(clip.speed, clip.sound_after or 0)
    if clip.reverse:
        before, after = after, before
    return start - before, end + after


def sound_reach(
    clip: Clip,
    file_seconds: Seconds,
    span: tuple[Seconds, Seconds],
    reel_length: Seconds,
) -> dict[str, tuple[Seconds, Seconds]]:
    start, end = footage_span(clip)
    before, after = max(0, start), max(0, file_seconds - end)
    if clip.reverse:
        before, after = after, before
    first, last = span
    return {
        "sound_before": (timing.reel_time(clip.speed, before), first),
        "sound_after": (timing.reel_time(clip.speed, after), reel_length - last),
    }


def kept_sound_edges(
    clip: Clip,
    file_seconds: Seconds,
    span: tuple[Seconds, Seconds],
    reel_length: Seconds,
) -> dict[str, Seconds]:
    reach = sound_reach(clip, file_seconds, span, reel_length)
    return {
        name: max(0, min(getattr(clip, name) or 0, *limits))
        for name, limits in reach.items()
    }


def follow_from(clip: Clip | Inset) -> float:
    return clip.in_ if clip.freeze or clip.reverse else clip.out


def reel_starts(clips: list[Clip]) -> list[tuple[Clip, float]]:
    starts = accumulate((clip.length for clip in clips), initial=0.0)
    return list(zip(clips, starts, strict=False))


class Slot(State):
    start: float
    end: float
    band: Band
    pinned: Clip | None = None


class Head(State):
    alternative: Letter
    revision: int


class Edit(Head):
    at: AwareDatetime
    actor: str
    command: str


class EditRead(Head):
    history_lines: int


class ClaudeReadEdit(State):
    by_session: dict[str, EditRead] = Field(default_factory=dict)


class Revision(Head):
    parent: int | None
    command: str
    actor: str | None = None
    settings: ProjectSettings
    clips: list[Clip]
    effects: list[Use] = Field(default_factory=list)
    insets: list[Inset] = Field(default_factory=list)
    collages: list[Collage] = Field(default_factory=list)
    sounds: list[Placed] = Field(default_factory=list)
    mix: Mix = Field(default_factory=Mix)
    pitch: int | None = None

    def fingerprinted(self) -> dict[str, Any]:
        found = self.model_dump()
        del found["pitch"]
        if not found["sounds"]:
            del found["sounds"]
        if not found["insets"]:
            del found["insets"]
        if not found["collages"]:
            del found["collages"]
        if self.mix == Mix():
            del found["mix"]
        if self.settings.grade.is_neutral:
            del found["settings"]["grade"]
        for inset, shown in zip(self.insets, found.get("insets", []), strict=True):
            for name in ("sound", "clean", "low_cut"):
                if getattr(inset, name) is None:
                    del shown[name]
            if not inset.reverse:
                del shown["reverse"]
            if inset.steady is None:
                del shown["steady"]
            if inset.matte is None:
                del shown["matte"]
            if not inset.window:
                del shown["window"]
            if not inset.track:
                del shown["track"]
        for clip, shown in zip(self.clips, found["clips"], strict=True):
            if clip.grade.is_neutral:
                del shown["grade"]
            if not clip.zones:
                del shown["zones"]
            if clip.making_of is None:
                del shown["making_of"]
            for name in ("freeze", "reverse"):
                if not shown[name]:
                    del shown[name]
            for name in ("sound", "clean", "low_cut", *SOUND_EDGES):
                if shown[name] is None:
                    del shown[name]
            if shown["steady"] is None:
                del shown["steady"]
            if shown["then"] == Then().model_dump():
                del shown["then"]
            if not shown["moves"]:
                del shown["moves"]
        return found


def begin(in_: float, video: Video) -> float:
    # Early enough to find a frame, even when the clip has only a few per second.
    return max(0, min(in_, video.duration - 1.5 / video.fps))


def chosen_pitch(folder: Folder) -> int | None:
    path = folder.artifacts / "pitches/pitches.json"
    if not path.exists():
        return None
    kept = json.loads(path.read_bytes()).get("pitches", [])
    return next((each["id"] for each in kept if each.get("state") == "chosen"), None)


def _edits(folder: Folder) -> Path:
    return folder.artifacts / "edits"


def revision_path(folder: Folder, head: Head) -> Path:
    name = f"r{head.revision:04}.json"
    return _edits(folder) / head.alternative / name


def load_revision(folder: Folder, head: Head | None = None) -> Revision:
    if head:
        path = revision_path(folder, head)
        if not path.exists():
            raise UserError(
                f"There is no revision {head.revision}{head.alternative}. Fix: leave "
                "--revision out of the pmag command, for the current one"
            )
        return Revision.load(path)
    path = _edits(folder) / "head.json"
    if not path.exists():
        raise UserError("There is no cut yet. Fix: pmag assemble")
    return Revision.load(revision_path(folder, Head.load(path)))


def asked_head(
    folder: Folder, revision: int | None, alternative: str | None
) -> Head | None:
    if alternative not in (None, *LETTERS):
        raise UserError("An alternative is a, b or c. Fix: choose one of them")
    if revision is None:
        if alternative:
            raise UserError("--alternative goes with --revision. Fix: add --revision")
        return None
    letter = alternative or load_revision(folder).alternative
    return Head.model_validate({"alternative": letter, "revision": revision})


def last_revision(folder: Folder) -> Revision | None:
    path = _edits(folder) / "head.json"
    head = Head.load(path) if path.exists() else None
    known = head and revision_path(folder, head).exists()
    return load_revision(folder) if known else None


def _setting_inputs(settings: ProjectSettings) -> dict[str, str]:
    kept = settings.model_dump(exclude={"grade"})
    return {f"settings.{k}": str(v) for k, v in kept.items()}


def same_cut(old: ProjectSettings, new: ProjectSettings) -> bool:
    kept: Any = {
        "exclude": {
            "vibe": True,
            "look": True,
            "grade": True,
            "formats": True,
            "framing": True,
            "colour_match": True,
            "song": {"fade_out", "steps_per_beat"},
        },
    }
    return old.model_dump(**kept) == new.model_dump(**kept)


def slowest(video: Video, fps: float) -> float:
    speed = fps / video.fps
    return speed if speed < 1 / TOLERANCE else 1  # Rates are measured a little off.


def too_slow(shown: Clip | Inset, file: File, fps: float) -> bool:
    assert file.video
    return timing.slowest(shown.speed) < slowest(file.video, fps) / TOLERANCE


def makes_pictures(shown: Clip | Inset, file: File, fps: float) -> bool:
    return not (shown.freeze or shown.reverse) and too_slow(shown, file, fps)


def repeats_pictures(shown: Clip | Inset, file: File, fps: float) -> bool:
    assert file.video
    if shown.freeze or makes_pictures(shown, file, fps):
        return False
    return timing.slowest(shown.speed) * file.video.fps < fps / TOLERANCE


def output_fps(folder: Folder, settings: ProjectSettings) -> float:
    found = presets(folder)
    names = settings.formats or found.defaults.formats
    known = [found.formats[name].fps for name in names if name in found.formats]
    return max(known, default=found.defaults.fps)


def assemble_step(folder: Folder) -> Step:
    place = folder.artifacts

    def inputs() -> dict[str, str]:
        paths = {
            "shots.json": folder.analysis / "shots.json",
            "audio/song.flac": song_path(folder),
        }
        found = {
            name: file_hash(path) if path.exists() else "missing"
            for name, path in paths.items()
        }
        settings = project_settings(folder)
        fps = f"{presets(folder).defaults.fps} {output_fps(folder, settings)}"
        changes = folder_settings(folder).song_changes
        if changes != SongChangesSettings():
            found["song_changes"] = str(changes)
        return found | _setting_inputs(settings) | {"fps": fps}

    return Step("assemble", place / "stamps", inputs)


def revision_numbers(folder: Folder, alternative: str) -> list[int]:
    paths = (_edits(folder) / alternative).glob("r[0-9]*[0-9].json")
    return sorted(int(path.stem[1:]) for path in paths)


def framed_parts(
    folder: Folder,
    settings: ProjectSettings,
    clips: list[Clip],
    insets: list[Inset],
    collages: list[Collage],
) -> tuple[list[Clip], list[Inset], list[Collage]]:
    insets = [each.model_copy() for each in insets]
    collages = [each.model_copy(deep=True) for each in collages]
    cells = [cell for collage in collages for cell in collage.cells]
    clips = [clip.model_copy(update={"slot": n}) for n, clip in enumerate(clips, 1)]
    if analysed(folder):
        shots = load_shots(folder)
        goal = middle(tone for tones in shots.tones.values() if (tone := middle(tones)))
        for shot in clips:
            shot.track = (
                _follow_track(shots.subjects, shot) if settings.framing.follow else []
            )
        for inset in insets:
            inset.track = (
                _follow_track(shots.subjects, inset) if settings.framing.follow else []
            )
        placed: list[Clip | Inset | Cell] = [*clips, *insets, *cells]
        for clip in placed:
            clip.subject = main_subject(_seconds(shots.subjects, clip))
            mine = middle(_seconds(shots.tones, clip))
            clip.gamma = (
                match(mine, goal, settings.colour_match) if mine and goal else None
            )
    return clips, insets, collages


def add_revision(
    folder: Folder,
    old: Revision | None,
    command: str,
    clips: list[Clip],
    alternative: Letter = "a",
    current: bool = True,
    effects: list[Use] | None = None,
    sounds: list[Placed] | None = None,
    mix: Mix | None = None,
    insets: list[Inset] | None = None,
    collages: list[Collage] | None = None,
) -> Revision:
    settings = project_settings(folder)
    if insets is None:
        insets = old.insets if old else []
    if collages is None:
        collages = old.collages if old else []
    clips, insets, collages = framed_parts(folder, settings, clips, insets, collages)
    if effects is None:
        effects = old.effects if old else []
    if sounds is None:
        sounds = old.sounds if old else []
    if mix is None:
        mix = old.mix if old else Mix()
    same = (
        (
            old.clips,
            old.settings,
            old.effects,
            old.sounds,
            old.mix,
            old.insets,
            old.collages,
        )
        if old
        else None
    )
    if old and same == (clips, settings, effects, sounds, mix, insets, collages):
        return old
    alternative = old.alternative if old else alternative
    new = Revision(
        alternative=alternative,
        revision=max(revision_numbers(folder, alternative), default=0) + 1,
        parent=old.revision if old else None,
        command=command,
        actor=actor(),
        settings=settings,
        clips=clips,
        effects=effects,
        insets=insets,
        collages=collages,
        sounds=sounds,
        mix=mix,
        pitch=chosen_pitch(folder),
    )
    note_edit(folder, new, command)
    new.save(revision_path(folder, new))
    if current:
        move_head(folder, new)
    return new


def _seconds[T](found: dict[str, list[T]], clip: Clip | Inset | Cell) -> list[T]:
    return seconds_during(found.get(clip.file, []), *footage_span(clip))


def _follow_track(
    found: dict[str, list[list[Subject]]], clip: Clip | Inset
) -> list[TrackPoint]:
    kind = subject_kind(_seconds(found, clip))
    if kind is None:
        return []
    first = max(0, floor(clip.in_ - 1))
    return subject_track(found[clip.file][first : ceil(clip.out + 1)], first, kind)


def note_edit(folder: Folder, new: Revision, command: str) -> None:
    head = {"alternative": new.alternative, "revision": new.revision}
    now = datetime.now().astimezone()
    edit = Edit.model_validate(
        {**head, "at": now, "actor": actor(), "command": command}
    )
    edit.append(folder.artifacts / HISTORY)
    note_claude_read(folder, new)


def _claude_session() -> str:
    # Claude Code gives each of its commands this id, and a new one after /clear.
    return os.environ.get("CLAUDE_CODE_SESSION_ID", "")


def note_claude_read(folder: Folder, head: Head | None = None) -> None:
    read = head or last_revision(folder)
    if actor() != "claude" or read is None:
        return
    lines = len(Edit.load_lines(folder.artifacts / HISTORY))
    place = {"alternative": read.alternative, "revision": read.revision}
    path = folder.artifacts / CLAUDE_READ_EDIT
    with locked(path.with_suffix(".lock")):
        kept = ClaudeReadEdit.load(path) if path.exists() else ClaudeReadEdit()
        kept.by_session[_claude_session()] = EditRead.model_validate(
            place | {"history_lines": lines}
        )
        kept.save(path)


def refuse_unread_change(folder: Folder) -> None:
    path, now = folder.artifacts / CLAUDE_READ_EDIT, last_revision(folder)
    if actor() != "claude" or now is None or not path.exists():
        return
    read = ClaudeReadEdit.load(path).by_session
    oldest = min(read.values(), key=lambda each: each.history_lines)
    seen = read.get(_claude_session(), oldest)
    unread = Edit.load_lines(folder.artifacts / HISTORY)[seen.history_lines :]
    if any(line.actor in OWNER_ACTORS for line in unread) and (
        _shown_and_played(load_revision(folder, seen)) != _shown_and_played(now)
    ):
        raise UserError(
            "The user changed the edit since you read it. "
            "Fix: pmag build --outline, then make your change again"
        )


def _shown_and_played(cut: Revision) -> tuple[object, ...]:
    settings = cut.settings
    return (
        *(cut.clips, cut.effects, cut.insets, cut.collages, cut.sounds, cut.mix),
        *(settings.song, settings.look, settings.grade),
    )


def changes_by_hand(
    folder: Folder, newest: Revision, since_revision: int = 0
) -> Iterator[tuple[Revision, Revision]]:
    history = Edit.load_lines(folder.artifacts / HISTORY)
    if not any(line.command == BY_HAND_COMMAND for line in history):
        return
    after = newest
    while after.parent is not None and after.revision > since_revision:
        parent = Head(alternative=after.alternative, revision=after.parent)
        before = load_revision(folder, parent)
        if after.command == BY_HAND_COMMAND:
            yield before, after
        after = before


def move_head(folder: Folder, new: Revision) -> None:
    head = Head(alternative=new.alternative, revision=new.revision)
    edits = _edits(folder)
    head.save(edits / "head.json")
    assemble_step(folder).amend(
        _setting_inputs(new.settings),
        [revision_path(folder, new), edits / "head.json"],
    )


def parts_shown(
    clips: list[Clip], insets: list[Inset], collages: list[Collage]
) -> dict[str, list[Part]]:
    shown: dict[str, list[Part]] = {}
    cells = (cell for collage in collages for cell in collage.cells)
    every: list[Clip | Inset | Cell] = [*clips, *insets, *cells]
    for each in every:
        shown.setdefault(each.file, []).append((each.in_, each.out))
    return shown


def used_parts(revision: Revision) -> dict[str, list[Part]]:
    return parts_shown(revision.clips, revision.insets, revision.collages)


def uses_left_out(
    insets: list[Inset], collages: list[Collage], left_out: set[str]
) -> tuple[list[int], list[int]]:
    return (
        [n for n, inset in enumerate(insets, 1) if inset.file in left_out],
        [
            n
            for n, each in enumerate(collages, 1)
            if any(cell.file in left_out for cell in each.cells)
        ],
    )


def _without_left_out(
    before: Revision | None, left_out: set[str]
) -> tuple[list[Inset], list[Collage]]:
    insets, collages = (before.insets, before.collages) if before else ([], [])
    gone_insets, gone_collages = uses_left_out(insets, collages, left_out)
    return (
        [x for n, x in enumerate(insets, 1) if n not in gone_insets],
        [x for n, x in enumerate(collages, 1) if n not in gone_collages],
    )


def assemble(
    folder: Folder, command: str = "assemble", alternatives: int = 1
) -> Revision:

    refuse_unread_change(folder)

    def work() -> tuple[Revision, list[Path]]:
        place = folder.artifacts
        found = load_shots(folder)
        settings = project_settings(folder)
        here = {file.id: file for file in kept_clips(folder) if file.kind == "video"}
        output = output_fps(folder, settings)
        left_out = left_out_files(folder)
        slow = {
            id: slowest(file.video, output)
            for id, file in here.items()
            if file.video and file.video.slow_motion
        }
        lengths = {id: length for id, length in found.lengths.items() if id in here}
        head = place / "edits/head.json"
        old = last_revision(folder)
        pinned = [
            clip
            for clip in (old.clips if old else [])
            if clip.pinned and footage_span(clip)[1] <= lengths.get(clip.file, 0) + 1e-6
        ]
        fps = presets(folder).defaults.fps
        if song_step(folder).status(needs={}).status != "ready":
            analyse_song(folder, partial(known_beats, folder))
        song = load_song(folder)
        shots = [s for s in found.shots if s.file in here]
        usable = [lengths[s.file] for s in _usable(shots, lengths, settings)]
        longest = max(usable or lengths.values(), default=0)
        heard = song_changes(folder) if song_path(folder).exists() else []
        changes = [change.at for change in heard]
        slots = cut_points(song, settings, fps, longest, changes)
        slots = keep_pinned(slots, pinned, int(longest * fps) / fps)
        if slots[-1].end > song.duration + 1 / fps:
            every = ", or all with: pmag edit unpin --all" if len(pinned) > 1 else ""
            raise UserError(
                "The pinned clips are longer than the rest of the song. Fix: unpin "
                f"one with: pmag edit unpin <number>{every}"
            )
        current = old.alternative if old else "a"
        made = [head]
        for letter in (*(x for x in LETTERS[:alternatives] if x != current), current):
            before = old
            if letter != current:
                numbers = revision_numbers(folder, letter)
                before = (
                    load_revision(
                        folder, Head(alternative=letter, revision=max(numbers))
                    )
                    if numbers
                    else None
                )
            chosen = fill(slots, shots, lengths, settings, song, letter, slow)
            insets, collages = _without_left_out(before, left_out)
            new = add_revision(
                folder,
                before,
                command,
                chosen,
                letter,
                letter == current,
                insets=insets,
                collages=collages,
            )
            made.append(revision_path(folder, new))
        return new, made

    return assemble_step(folder).run(work)


def cut_points(
    song: Song,
    settings: ProjectSettings,
    fps: float,
    longest: float,
    changes: Sequence[Seconds] = (),
) -> list[Slot]:
    heard_from, reel_start = settings.song.start, settings.song.reel_start
    last = min(reel_start + settings.length, song.duration)
    if song.duration - heard_from <= SHORTEST_SECONDS:
        raise UserError(
            f"The song is {song.duration:.1f} s long, so a reel can't start at "
            f"{heard_from:g} s. Fix: pmag set song.start=0"
        )
    if last - heard_from <= SHORTEST_SECONDS:
        raise UserError(
            f"The song comes in after {settings.song.delay:g} s, which leaves too little "
            f"of a {settings.length:g} s reel for it. Fix: pmag set "
            "song.delay=<shorter>, or a longer length="
        )
    starts = [
        (max(start, heard_from), band, start >= heard_from and _near(start, changes))
        for start, band in _starts(song, settings.pacing, changes)
        if start < last - SHORTEST_SECONDS
    ]
    places = _apart(starts)
    wanted = settings.pacing.max_seconds + 0.1
    slots = []
    if settings.song.delay >= SHORTEST_SECONDS:
        slots = _silence(reel_start, heard_from, min(longest - 1 / fps, wanted))
    elif settings.song.delay:
        places[0] = (reel_start, places[0][1])
    for (start, band), (end, _) in pairwise([*places, (last, "mid")]):
        edges = _split(start, end, song.beats, longest - 1 / fps, wanted)
        slots += [Slot(start=a, end=b, band=band) for a, b in pairwise(edges)]

    frames = int((last - reel_start) * fps + 0.001)

    def on_frame(time: float) -> float:
        return round(
            reel_start + min(frames, frame_at(time - reel_start, fps)) / fps, 6
        )

    return [
        Slot(start=on_frame(s.start), end=on_frame(s.end), band=s.band) for s in slots
    ]


def _silence(reel_start: float, heard_from: float, longest: float) -> list[Slot]:
    count = ceil((heard_from - reel_start) / longest)
    edges = [
        reel_start + (heard_from - reel_start) * number / count
        for number in range(count)
    ]
    return [Slot(start=a, end=b, band="low") for a, b in pairwise([*edges, heard_from])]


def _apart(starts: list[tuple[float, Band, bool]]) -> list[tuple[float, Band]]:
    places: list[tuple[float, Band]] = []
    last_is_change = False
    for start, band, changed in starts:
        if not places or start - places[-1][0] >= SHORTEST_SECONDS:
            places.append((start, band))
            last_is_change = changed
        elif changed and not last_is_change and len(places) > 1:
            places[-1] = (start, band)
            last_is_change = True
        else:
            places[-1] = (places[-1][0], band)
    return places


def _near(start: Seconds, changes: Sequence[Seconds]) -> bool:
    return any(abs(change - start) < 0.1 for change in changes)


def _starts(
    song: Song, pacing: Pacing, changes: Sequence[Seconds]
) -> Iterator[tuple[float, Band]]:
    for band, run in groupby(song.bars, key=lambda bar: bar.band):
        number, unit = getattr(pacing, band).split()
        every = int(number)
        place = 0
        for bar in run:
            if _near(bar.start, changes):
                place = 0
            inside = {c for c in changes if bar.start + 0.1 <= c < bar.end - 0.1}
            if unit.startswith("beat"):
                yield bar.start, band
                # The first beat of the bar can be a little off its start.
                beats = [b for b in song.beats if bar.start + 0.1 <= b < bar.end]
                inside.update(
                    beat
                    for beat in beats[every - 1 :: every]
                    if bar.start + SHORTEST_SECONDS
                    <= beat
                    <= bar.end - SHORTEST_SECONDS
                )
            elif place % every == 0:
                yield bar.start, band
            yield from ((start, band) for start in sorted(inside))
            place += 1


def _split(
    start: float, end: float, beats: list[float], longest: float, wanted: float
) -> list[float]:
    inside = [
        b for b in beats if start + SHORTEST_SECONDS <= b <= end - SHORTEST_SECONDS
    ]
    if end - start <= (min(longest, wanted) if inside else longest):
        return [start, end]
    if not inside:
        raise UserError(
            f"No clip is long enough for the {end - start:.1f} s from {start:.1f} s "
            "in the song. Fix: add a longer clip to the project, or start at a later "
            "part of the song with: pmag set song.start=<seconds>"
        )
    middle = min(inside, key=lambda beat: abs(beat - (start + end) / 2))
    before = _split(start, middle, beats, longest, wanted)
    return before[:-1] + _split(middle, end, beats, longest, wanted)


def keep_pinned(slots: list[Slot], pinned: list[Clip], longest: float) -> list[Slot]:
    waiting = sorted(pinned, key=lambda clip: clip.slot)
    if not waiting:
        return slots
    now, end = slots[0].start, slots[-1].end
    found: list[Slot] = []
    while True:
        free = end - now - sum(clip.length for clip in waiting)
        band = next((slot.band for slot in slots if slot.end > now), slots[-1].band)
        clip = None
        if waiting and (waiting[0].slot == len(found) + 1 or free < SHORTEST_SECONDS):
            clip = waiting.pop(0)
            length = clip.length
        elif free < SHORTEST_SECONDS:
            return found
        else:
            length = (
                next(s.end for s in slots if s.end > now + SHORTEST_SECONDS - 1e-6)
                - now
            )
            if free - length < SHORTEST_SECONDS:
                length = free
            length = min(length, longest)
        stop = round(now + length, 6)
        found.append(Slot(start=now, end=stop, band=band, pinned=clip))
        now = stop


def centre(shot: Shot, length: float, room: float) -> float:
    return min(max(0, (shot.in_ + shot.out - length) / 2), room)


def _wanted(settings: ProjectSettings) -> set[str]:
    heroes = {hero.partition("@")[0] for hero in settings.hero_shots}
    return heroes | {*settings.must_include}


def _usable(
    shots: list[Shot], durations: dict[str, float], settings: ProjectSettings
) -> list[Shot]:
    wanted = _wanted(settings)
    return [
        shot
        for shot in shots
        if shot.file in durations
        and (
            shot.id in wanted
            or shot.id not in settings.exclude
            and settings.ratings.get(shot.id, 5) >= settings.min_rating
        )
    ]


class _Place(NamedTuple):
    number: int
    file: str
    in_: float
    out: float
    shot: Shot | None = None
    worth: float = 0


class _Reel:
    def __init__(
        self,
        slots: list[Slot],
        shots: list[Shot],
        durations: dict[str, float],
        settings: ProjectSettings,
        letter: Letter,
        slow: dict[str, float],
    ) -> None:
        self.slow = slow
        self.slots, self.durations, self.settings = slots, durations, settings
        usable = _usable(shots, durations, settings)
        self.unwanted = [shot for shot in shots if shot not in usable]
        shots = usable

        def lively(shot: Shot) -> tuple[float, str]:
            return shot.scores.motion * shot.scores.steadiness, shot.id

        self.liveliness = {
            shot.id: place / max(1, len(shots) - 1)
            for place, shot in enumerate(sorted(shots, key=lively))
        }
        self.taste = {
            shot.id: Random(f"{letter} {shot.id}").uniform(0, 0.3)
            if letter != "a"
            else 0
            for shot in shots
        }
        self.places: dict[int, _Place] = {}
        for number, slot in enumerate(slots):
            if clip := slot.pinned:
                self.places[number] = _Place(number, clip.file, *footage_span(clip))

    def shown(self, file: str, *without: int) -> list[_Place]:
        return [
            place
            for place in self.places.values()
            if place.file == file and place.number not in without
        ]

    def speed(self, number: int, file: str) -> float:
        slowed = self.slots[number].band in self.settings.slowmo_in
        return self.slow.get(file, 1) if slowed else 1

    def place(self, number: int, shot: Shot, shown: list[_Place]) -> _Place | None:
        slot, weights = self.slots[number], self.settings.weights
        length = (slot.end - slot.start) * self.speed(number, shot.file)
        room = self.durations[shot.file] - length
        if room < 0:
            return None
        middle = centre(shot, length, room)
        unwanted = [other for other in self.unwanted if other.file == shot.file]
        seen: list[_Place | Shot] = [*shown, *unwanted]
        begins = np.array([old.in_ for old in seen])
        ends = np.array([old.out for old in seen])
        starts = np.array([middle, 0, room, *(begins - length), *ends])
        starts = starts[(starts >= 0) & (starts <= room)]
        latest = np.minimum.outer(starts + length, ends)
        again = (latest - np.maximum.outer(starts, begins)).clip(0).round(3)
        again[:, len(shown) :] *= 100
        again = again.sum(axis=1)
        first = np.lexsort((starts, abs(starts - middle), again))[0]
        start, repeated = float(starts[first]), float(again[first])
        known = min(start + length, shot.out) - max(start, shot.in_)
        good = weights.quality * shot.total
        good += weights.energy * _fit(slot.band, self.liveliness[shot.id])
        stars = self.settings.ratings.get(shot.id, 3)
        worth = (
            good * max(0, known) / length
            + weights.rating * (stars - 3) / 2
            + self.taste[shot.id]
            - 100 * repeated
        )
        start, end = round(start, 6), round(start + length, 6)
        return _Place(number, shot.file, start, end, shot, worth)

    def value(self, place: _Place, shown: list[_Place]) -> float:
        alike = sum(
            1
            + (abs(old.number - place.number) == 1)
            + (
                old.in_ - place.out < NEAR_SECONDS
                and place.in_ - old.out < NEAR_SECONDS
            )
            for old in shown
        )
        return place.worth - self.settings.weights.variety * alike

    def options(self, number: int, shots: list[Shot]) -> Iterator[tuple[float, _Place]]:
        for shot in shots:
            shown = self.shown(shot.file)
            if place := self.place(number, shot, shown):
                yield self.value(place, shown), place

    def improve(self, numbers: list[int]) -> None:
        for a, b in combinations(numbers, 2):
            if b - a > REACH_SLOTS:
                continue
            old_a, old_b = self.places[a], self.places[b]
            assert old_a.shot and old_b.shot
            new_a = self.place(a, old_b.shot, self.shown(old_b.file, a, b))
            if not new_a:
                continue
            beside = self.shown(old_a.file, a, b)
            if new_a.file == old_a.file:
                beside.append(new_a)
            new_b = self.place(b, old_a.shot, beside)
            if new_b and self._pair(new_a, new_b) > self._pair(old_a, old_b) + 1e-9:
                self.places |= {a: new_a, b: new_b}

    def _pair(self, a: _Place, b: _Place) -> float:
        return sum(
            self.value(place, self.shown(place.file, a.number, b.number))
            for place in (a, b)
        )


def fill(
    slots: list[Slot],
    shots: list[Shot],
    durations: dict[str, float],
    settings: ProjectSettings,
    song: Song,
    letter: Letter = "a",
    slow: dict[str, float] | None = None,
) -> list[Clip]:
    heroes = dict(hero.partition("@")[::2] for hero in settings.hero_shots)
    wanted = _wanted(settings)
    reel = _Reel(slots, shots, durations, settings, letter, slow or {})
    shots = _usable(shots, durations, settings)
    pinned = {slot.pinned.shot for slot in slots if slot.pinned}
    waiting = {s.id: s for s in shots if s.id in wanted and s.id not in pinned}

    strong = _strong_moments(slots, song, settings.song.start)
    for id, at in sorted(heroes.items(), key=lambda hero: not hero[1]):
        for number in strong.get(at) or strong[""]:
            if id not in waiting or number in reel.places:
                continue
            if place := reel.place(number, waiting[id], reel.shown(waiting[id].file)):
                reel.places[number] = place
                del waiting[id]
    free = [number for number in range(len(slots)) if number not in reel.places]
    for shot in sorted(waiting.values(), key=lambda s: (durations[s.file], s.id)):
        options = [
            option
            for number in free
            if number not in reel.places
            for option in reel.options(number, [shot])
        ]
        if not options:
            several = sum(slot.pinned is not None for slot in slots) > 1
            every = " (all at once: pmag edit unpin --all)" if several else ""
            raise UserError(
                f"There is no room for {shot.id}, which must be in the reel. Fix: make "
                f"the reel longer, unpin a clip{every}, or take a shot out of "
                "hero_shots or must_include with pmag set"
            )
        place = max(options, key=lambda option: option[0])[1]
        reel.places[place.number] = place
    for number in free:
        if number not in reel.places:
            options = [*reel.options(number, shots)]
            if not options:
                raise UserError(
                    "There are no shots to use. Fix: add clips to the project, or allow "
                    "more shots with: pmag set exclude=null exclude_clips=null "
                    "min_rating=1"
                )
            reel.places[number] = max(options, key=lambda option: option[0])[1]
    reel.improve(free)
    return [_clip(reel, number, heroes) for number in range(len(slots))]


def _strong_moments(
    slots: list[Slot], song: Song, heard_from: Seconds
) -> dict[str, list[int]]:

    def middle(number: int) -> float:
        return (slots[number].start + slots[number].end) / 2

    def energy(number: int) -> float:
        return max(
            (b.energy for b in song.bars if b.start <= middle(number) < b.end),
            default=0,
        )

    numbers = [*range(len(slots))]
    numbers = [n for n in numbers if middle(n) >= heard_from] or numbers
    runs = [[*run] for _, run in groupby(numbers, key=lambda n: slots[n].band)]
    found: dict[str, list[int]] = {}
    runs.sort(key=lambda run: max(map(energy, run)))
    for run in runs:
        band = slots[run[0]].band
        found[band] = run + found.get(band, [])
    return found | {"end": numbers[::-1], "": [runs[-1][0], numbers[-1]]}


def _clip(reel: _Reel, number: int, heroes: dict[str, str]) -> Clip:
    slot, place = reel.slots[number], reel.places[number]
    if slot.pinned:
        return slot.pinned
    shot, settings = place.shot, reel.settings
    assert shot
    reasons = []
    if shot.id in heroes:
        reasons.append("hero shot")
    elif shot.id in settings.must_include:
        reasons.append("must be in the reel")
    if stars := settings.ratings.get(shot.id):
        reasons.append(f"{stars} of 5 stars")
    reasons.append(f"quality {shot.total:.2f}")
    suits = _fit(slot.band, reel.liveliness[shot.id])
    reasons.append(f"{suits:.0%} fit for a {slot.band}-energy part")
    if others := len(reel.shown(shot.file, number)):
        reasons.append(f"1 of {others + 1} shots from this clip")
    speed = reel.speed(number, shot.file)
    if speed < 1:
        reasons.append("slow motion")
    times: dict[str, Any] = {"in": place.in_, "out": place.out, "speed": speed}
    return Clip(
        slot=number + 1,
        shot=shot.id,
        file=shot.file,
        **times,
        why=", ".join(reasons),
    )


def _fit(band: Band, liveliness: float) -> float:
    wanted = {"low": 0, "mid": 0.5, "high": 1}[band]
    return 1 - abs(liveliness - wanted)
