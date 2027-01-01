import hashlib
import json
import math
import re
import tempfile
import wave
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import (
    AbstractContextManager,
    contextmanager,
    nullcontext,
    suppress,
)
from contextvars import ContextVar, copy_context
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from itertools import pairwise
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Semaphore
from typing import NamedTuple, NoReturn

import numpy as np
from numpy.typing import NDArray
from pydantic import Field, ValidationError

from pocketmagpie import (
    camera_hold,
    collage,
    colour,
    compose,
    cutout_checks,
    effects,
    flicker,
    health,
    held_pictures,
    insets,
    making_of,
    mattes,
    moves,
    plates,
    recipes,
    shape_follow,
    shrunk_copies,
    signoff,
    steady,
    text_engine,
    timing,
    tools,
    transitions,
    zones,
)
from pocketmagpie.assemble import (
    Clip,
    Revision,
    begin,
    load_revision,
    makes_pictures,
    reel_starts,
    too_slow,
    used_parts,
    uses_left_out,
)
from pocketmagpie.cell_edges import cell_edge
from pocketmagpie.collage_room import room_warnings
from pocketmagpie.compose import OUT, RGB, box_pixels
from pocketmagpie.cutouts import Unjudged, cutout_inputs, made_in_turn, note_unjudged
from pocketmagpie.effects import magpie
from pocketmagpie.effects.base import DIFFERENCE_VERSION, HELD_PICTURE, STATED_SIZE
from pocketmagpie.follow import follow_path
from pocketmagpie.framing import Box, Crop, Mode, fits_whole, view
from pocketmagpie.insets import Inset
from pocketmagpie.keys import Key, moved_in_time
from pocketmagpie.layers import made_by_one_thread, paint
from pocketmagpie.library import hash_of
from pocketmagpie.machine_budget import (
    MachineBudget,
    NotStarted,
    budget_in_use,
    budget_of_this_machine,
    cores_of_this_machine,
    ending_with_the_first_failure,
    processors_of_this_machine,
    room_for,
    turn_at_making_pictures,
)
from pocketmagpie.machines import (
    PieceCount,
    cancellable,
    counting_pieces,
    job,
    render_holder,
    turn_at_rendering,
)
from pocketmagpie.pointed import PointedObject, SoftObject, ZoneOutline
from pocketmagpie.presets import (
    MAX_EDGE,
    MIN_EDGE,
    Format,
    Presets,
    Signoff,
    check_formats,
    decoder,
    fit,
    h264,
    presets,
    unrendered_parts,
    without_a_sharp_start,
)
from pocketmagpie.project import (
    Framing,
    Look,
    ProjectSettings,
    video_prefix,
    workflow_of_video,
)
from pocketmagpie.proxies import (
    clips,
    keeps_every_frame,
    proxy_path,
    proxy_size,
    reads_original,
    ready_proxy,
)
from pocketmagpie.scan import File, clip_video, moving_video, original
from pocketmagpie.shot_object import (
    Shot,
    clip_of_cell,
    clip_of_inset,
    object_in_shot,
    refuse_past_shot,
    refuse_unfollowed,
    scenery_in_shot,
    shot_number_at,
    shot_of,
    shot_shown_at,
    visible_part,
    zone_in_shot,
)
from pocketmagpie.shrunk_copies import ClipRead, RoomOnDisk, ShrunkCopy
from pocketmagpie.song import analysis_path, load_song, song_path
from pocketmagpie.sound import clip_voices, mix
from pocketmagpie.sound.library import sound_notes, used_hashes
from pocketmagpie.state import (
    Busy,
    CutoutNotReady,
    Folder,
    Seconds,
    State,
    Step,
    UserError,
    and_joined,
    empty_folder,
    fingerprint,
    folder_settings,
    frame_at,
    locked,
    refuse_links,
    short_fingerprint,
    write_atomically,
)
from pocketmagpie.steady import Held, HeldPicture, Reading, Stabilising, Steadying
from pocketmagpie.timing import FollowPath, Playback, Speed
from pocketmagpie.tools import (
    NotMadeYet,
    Stalled,
    ToolError,
    colour_tags,
    ffmpeg_reads_options_from_files,
    only_what_is_made,
    required_tools,
    run_tool,
    stream_values,
)
from pocketmagpie.transitions.dip import hold_frames
from pocketmagpie.used_songs import save_used_song
from pocketmagpie.windows import (
    Joined,
    behind_problems,
    carrying_shot,
    in_shot_problems,
    last_shot_problem,
    object_problems,
    plan,
    shot_frames,
    used_versions,
    window_frames,
)

REVERSED_PIECE_FRAMES = 64
# A long shot of a draft is drawn in parts, so that a join falls on a keyframe of the whole
# shot, where the encoder starts afresh anyway. On four cloud processors, a busy 13 s shot
# took 94 to 98 s whole, 75 s in parts of 60, 64 to 70 s in 100 and 61 to 68 s in 200, which
# needed 2 GB more.
KEYFRAME_INTERVALS_OF_A_PART = 2
# A piece with effects is drawn as if it began this far into the reel, so that its filters
# stay the same when it moves. Not at zero: ffmpeg's fade takes no negative start, and an
# effect may start long before the piece.
PIECES_BEGIN_SECONDS = 3600

type SegmentMaker = Callable[
    [
        Callable[[], None],
        Folder,
        str,
        list[tuple[Path, str, Speed]],
        list[str],
        float,
    ],
    Path,
]


class _Softer(str):
    pass


class Rendered(State):
    files: list[str]
    revision: int
    warnings: list[str]
    looks_softer: list[str] = Field(
        default_factory=list,
        description="The warnings that only say a video is enlarged. The page words them "
        "itself.",
    )
    credits: list[str] = Field(default_factory=list)


def song_fingerprint(folder: Folder) -> str:
    song = song_path(folder)
    return hash_of(song) if song.exists() else recipes.MISSING


def render_inputs(folder: Folder, cut: Revision) -> dict[str, str]:
    files = {file.id: file for file in clips(folder)}
    used: list[Clip | Inset] = [*cut.clips, *cut.insets]
    found = presets(folder)
    drawn = _drawn_effects(cut, found, found.defaults.fps)
    cells = [cell for each in cut.collages for cell in each.cells]
    blends = [use.settings.get("blend") for use in drawn]
    blends += [inset.blend for inset in cut.insets]
    unrendered = unrendered_parts(found, cut.settings.formats)
    return {
        "revision": fingerprint(cut.fingerprinted()),
        recipes.SONG_KEY: song_fingerprint(folder),
        **used_hashes(cut.sounds),
        **effects.used_hashes(drawn),
        **effects.used_inputs(folder, drawn),
        **mattes.used_versions(insets.matte_names(cut.insets)),
        **mattes.used_inputs(folder, insets.matte_names(cut.insets)),
        **used_versions(cut.clips),
        **moves.used_versions([use for each in used for use in each.moves]),
        "presets": fingerprint(
            found.model_dump(exclude={"proxy": True, "graded_copy": True, **unrendered})
        ),
        recipes.CLIPS_KEY: fingerprint(
            [
                proxy_path(folder, files[clip.file]).name
                if clip.file in files
                else recipes.MISSING
                for clip in [*used, *cells]
            ]
        ),
        **({"collage": str(collage.VERSION)} if cells else {}),
        **({"signoff": str(signoff.VERSION)} if found.signoff.end_card else {}),
        **({"paint": str(paint.VERSION)} if any(i.paint for i in cut.insets) else {}),
        **({"blend": str(DIFFERENCE_VERSION)} if "difference" in blends else {}),
        **_voices_inputs(used),
        **_zone_inputs(folder, used),
        **_effect_object_inputs(folder, drawn, cut.collages),
        **_then_object_inputs(folder, cut.clips),
        **_making_of_inputs(cut.clips),
    }


def _drawn_effects(cut: Revision, found: Presets, fps: float) -> list[effects.Use]:
    made = [
        use
        for clip, starts in reel_starts(cut.clips)
        if clip.making_of
        for use in making_of.uses(clip.making_of, clip.zones, starts, clip.length, fps)
    ]
    return [*magpie.shown_uses(cut.effects, found), *made]


def _making_of_inputs(shown: list[Clip]) -> dict[str, str]:
    used = any(clip.making_of for clip in shown)
    return {"making_of": str(making_of.VERSION)} if used else {}


def _voices_inputs(shown: list[Clip | Inset]) -> dict[str, str]:
    kept = sorted({each.voices for each in shown if each.voices})
    if not kept:
        return {}
    return {"voices": " ".join(clip_voices.version(voices) for voices in kept)}


def _zone_inputs(folder: Folder, shown: list[Clip | Inset]) -> dict[str, str]:
    used = [zone for clip in shown for zone in clip.zones]
    found = {}
    if used:
        found["zones"] = str(zones.ZONES_VERSION)
        found["zones/follow"] = str(shape_follow.FOLLOW_VERSION)
    if any(zone.object for zone in used):
        found["zones/inputs"] = cutout_inputs(folder)
    return found


def _effect_object_inputs(
    folder: Folder, uses: list[effects.Use], collages: list[collage.Collage]
) -> dict[str, str]:
    cut_out = any(use.settings.get("object") for use in uses)
    if not cut_out and not any(map(collage.reads_cut_outs, collages)):
        return {}
    return {
        "effects/object": str(zones.ZONES_VERSION),
        "effects/object/inputs": cutout_inputs(folder),
    }


def _then_object_inputs(folder: Folder, shown: list[Clip]) -> dict[str, str]:
    if not any(clip.then.settings.get("object") for clip in shown):
        return {}
    return {
        "then/object": str(zones.ZONES_VERSION),
        "then/object/inputs": cutout_inputs(folder),
    }


def render_step(folder: Folder, *, final: bool) -> Step:
    def inputs() -> dict[str, str]:
        return render_inputs(folder, load_revision(folder))

    name = "final" if final else "draft"
    stamps = folder.artifacts / "stamps"
    return Step(name, stamps, inputs)


# WITH_BARS in app/steps.js: change both together.
WITH_BARS = "_with_bars"


class Made(State):
    name: str
    format: str
    revision: int
    alternative: str
    final: bool
    at: datetime
    current: bool


def recipe_fingerprints(folder: Folder, video: Path) -> dict[str, str] | None:
    path = recipes.recipes_folder(folder) / f"{video.stem}.json"
    if not path.exists():
        return None
    try:
        return recipes.Recipe.load(path).render_fingerprints
    except (UserError, OSError, ValidationError):
        return None


def _was_made_from(folder: Folder, video: Path, cut: str | None) -> bool:
    if not cut:
        return False
    made_from = recipe_fingerprints(folder, video)
    return made_from is not None and fingerprint(made_from) == cut


def rendered(folder: Folder, cut: str | None) -> dict[Path, Made]:
    current: set[Path] = set()
    for final in (False, True):
        step = render_step(folder, final=final)
        if cut and (stamp := step.stamp()) and fingerprint(stamp.inputs) == cut:
            current |= {
                (step.stamps.parent / output).resolve() for output in stamp.outputs
            }
    found = {}
    for place, kind in ((_place(folder, False), "-draft"), (_place(folder, True), "")):
        name = re.compile(
            f".+-([a-z0-9_]+)-r([0-9]+)([a-z]?){kind}-[0-9a-f]{{8}}[.]mp4"
        )
        for path in place.glob("*.mp4"):
            parts = name.fullmatch(path.name)
            if not parts or path.is_symlink():
                continue
            if workflow_of_video(folder, path.name) != folder.workflow:
                continue
            with suppress(FileNotFoundError):  # It was deleted just now.
                found[path] = Made(
                    name=path.name,
                    format=parts[1],
                    revision=int(parts[2]),
                    alternative=parts[3] or "a",
                    final=not kind,
                    at=datetime.fromtimestamp(path.stat().st_mtime).astimezone(),
                    current=path.resolve() in current
                    or _was_made_from(folder, path, cut),
                )
    return dict(sorted(found.items(), key=lambda item: item[1].at, reverse=True))


def _place(folder: Folder, final: bool) -> Path:
    return folder.root / "Exports" if final else folder.output


LONGEST_TRIAL_SECONDS = 15


def _silence(into: Path) -> Path:
    path = into / "silence.wav"
    if not path.exists():
        refuse_links(path)
        with wave.open(str(path), "wb") as silent:
            silent.setnchannels(2)
            silent.setsampwidth(2)
            silent.setframerate(mix.PLACING_RATE)
            silent.writeframes(
                bytes(4 * mix.PLACING_RATE * (LONGEST_TRIAL_SECONDS + 1))
            )
    return path


def _from_the_start(cut: Revision) -> Revision:
    heard = cut.settings.song.model_copy(update={"start": 0})
    settings = cut.settings.model_copy(update={"song": heard})
    return cut.model_copy(update={"settings": settings})


@contextmanager
def render_lock(folder: Folder, step: Step, holder: str = "") -> Iterator[None]:
    settings = folder_settings(folder).health
    health.wait_for_room("rendering", settings)
    with turn_at_rendering(folder, step, holder):
        health.require_room(settings)
        yield


@contextmanager
def edit_and_video_held(step: Step) -> Iterator[None]:
    holder = render_holder(step.name)
    edit_lock = step.stamps / "edit.lock"
    with locked(edit_lock, holder=holder), locked(step.lock, holder=holder):
        yield


@contextmanager
def partial_drafts(folder: Folder) -> Iterator[Path]:
    step = render_step(folder, final=False)
    with cancellable(step.stamps), render_lock(folder, step):
        cache = folder.state / "cache/trials" / folder.workflow
        empty_folder(folder, cache)
        cache.mkdir(parents=True, exist_ok=True)
        try:
            yield cache
        finally:
            empty_folder(folder, cache)


def render(folder: Folder, *, final: bool, confirmed: str | None = None) -> Rendered:
    load_revision(folder)
    step = render_step(folder, final=final)
    with cancellable(step.stamps):
        health.wait_for_room("rendering", folder_settings(folder).health)
        return _rendered_now(folder, step, final=final, confirmed=confirmed)


def _rendered_now(
    folder: Folder, step: Step, *, final: bool, confirmed: str | None
) -> Rendered:
    started = None

    def check() -> None:
        if started and fingerprint(step.inputs()) != started:
            raise UserError(
                "Something changed during the render, such as a preset, so it stopped. "
                "Fix: start again"
            )

    def work() -> tuple[Rendered, list[Path]]:
        health.require_room(folder_settings(folder).health)
        cut = load_revision(folder)
        found = presets(folder)
        paths, warnings = [], []
        names = cut.settings.formats or found.defaults.formats
        check_formats(found, names)
        inputs = render_inputs(folder, cut)
        with counting_pieces(step, len(names)) as count:
            for name in names:
                path, warning = render_cut(
                    folder, cut, name, check, final=final, count=count
                )
                paths.append(path)
                warnings += [each for each in warning if each not in warnings]
                warnings += _keep_recipe(folder, cut, name, path, final, inputs)
        warnings += _keep_used_song(folder, cut)
        warnings += [
            each.text
            for each in soft_zooms(
                folder, cut.clips, cut.insets, cut.collages, cut.settings
            )
        ]
        sound_warnings, credits = sound_notes(use.sound for use in cut.sounds)
        return (
            Rendered(
                files=[str(path) for path in paths],
                revision=cut.revision,
                warnings=warnings + sound_warnings,
                looks_softer=[each for each in warnings if isinstance(each, _Softer)],
                credits=credits,
            ),
            paths,
        )

    if not final:
        with job(folder, step):
            return step.run(work)
    with edit_and_video_held(step):
        started = fingerprint(step.inputs())
        if confirmed is not None and started != confirmed:
            raise UserError(
                "The cut changed after you saw it, so nothing was rendered. Fix: look "
                "at it again."
            )
        with job(folder, step):
            return step.run(work)


def _keep_recipe(
    folder: Folder,
    cut: Revision,
    name: str,
    output: Path,
    final: bool,
    inputs: dict[str, str],
) -> list[str]:
    try:
        if not recipes.describes(folder, output):
            recipes.write(folder, cut, name, output, final, inputs)
    except Exception as error:  # noqa: BLE001
        return [f"The recipe of {output.name} couldn't be written: {error}"]
    return []


def _keep_used_song(folder: Folder, cut: Revision) -> list[str]:
    try:
        save_used_song(folder, cut)
    except (UserError, OSError, ValidationError) as error:
        said = "The video is ready, but its song couldn't be saved for your next ones"
        return [f"{said}: {error}"]
    return []


def render_cut(
    folder: Folder,
    cut: Revision,
    name: str,
    check: Callable[[], None] | None = None,
    *,
    final: bool,
    into: Path | None = None,
    trial: bool = False,
    count: PieceCount | None = None,
) -> tuple[Path, list[str]]:
    _require_render_tools(cut)
    song = song_path(folder)
    if trial and not song.is_file():
        assert into
        cut, song = _from_the_start(cut), _silence(into)
    start = cut.settings.song.start
    analysed = not trial or analysis_path(folder).exists()
    if analysed and start >= load_song(folder).duration:
        raise UserError(f"The song ends before {start} s. Fix: choose an earlier start")
    reel_plan = _reel_plan(folder, cut, name, final=final)
    shoot, warnings = reel_plan.shoot, reel_plan.warnings
    found, style, files = presets(folder), shoot.style, shoot.files
    width, height = shoot.size
    reel = _mix_reel(folder, cut, song, files, style.fps)
    length = reel.length
    voices = mix.voices(cut, reel, warnings)
    one_made = count.one_made if count else _not_counted
    if count:
        count.next_video(reel_plan.piece_count())
    drawing = (
        nullcontext(partial(_make_and_count, one_made))
        if reel_plan.reads_finished_shots()
        else _segments_in_parallel(folder, one_made)
    )
    with drawing as make:
        segments = _segments_of_the_reel(reel_plan, make)
    warnings += shoot.room_in_collages()
    card_frames = 0
    if found.signoff.end_card and not trial:
        card_frames = round(found.signoff.seconds * style.fps)
        card = _end_card(
            folder,
            segments[-1],
            (width, height),
            style.fps,
            card_frames,
            shoot._encode(),
            found.signoff,
        )
        segments.append(card)
    card_seconds = card_frames / style.fps

    audio = found.audio
    loudness_filter = mix.loudness(voices, length, audio.loudness_lufs)
    sounded = voices._replace(tail=card_seconds)
    options = [
        *("-map", "0:v:0", "-map", sounded.output(1), "-c:v", "copy"),
        *sounded.filters(length, 1, loudness_filter),
        *("-c:a", "aac", "-b:a", f"{audio.bitrate_kbps}k", "-movflags", "+faststart"),
    ]
    song_voice, *other_voices = voices.each
    sources = [
        song_voice.hash,
        *(segment.name for segment in segments),
        *(voice.hash for voice in other_voices),
    ]
    made = fingerprint([*sources, *map(str, options), start])
    place = into or _place(folder, final)
    kind = "" if final else "-draft"
    # The name says what is in it, so a video with this name is never replaced.
    short = made.removeprefix("b2:")[:8]
    letter = "" if cut.alternative == "a" else cut.alternative
    output = (
        place
        / f"{video_prefix(folder)}-{name}-r{cut.revision}{letter}{kind}-{short}.mp4"
    )
    if check:
        check()
    if not output.exists():
        refuse_links(output)
        place.mkdir(exist_ok=True)
        try:
            run_tool(
                "ffmpeg",
                *voices.inputs,
                *options,
                join=segments,
                output=output,
                folder=place,
                timeout=60 + 10 * (length + card_seconds),
                while_working=True,
            )
        except ToolError as error:
            raise ToolError(
                f"The shots couldn't be joined. Fix: delete {segments[0].parent} and "
                f"try again. {error}"
            ) from error
    return output, warnings


def _reading(
    number: int, clips: list[Clip], counts: list[int], windows: dict[int, Joined]
) -> Reading:
    earlier, later = windows.get(number - 1), windows.get(number)
    lead = (
        earlier.before
        if earlier and transitions.needs_overlap(clips[number - 1].then.transition)
        else 0
    )
    skip = earlier.after if earlier else 0
    tail = later.before if later else 0
    ends = []
    if counts[number] - skip - tail > 0:
        ends.append(counts[number] - tail)
    if later:
        ends.append(counts[number] - later.before + later.frames)
    if earlier:
        ends.append(earlier.frames - lead)
    return Reading(-lead, max(ends, default=0))


def _stabilising(
    folder: Folder,
    final: bool,
    file: File,
    shown: Clip | Inset,
    reading: Reading,
    fps: float,
    size_to_make: Callable[[tuple[int, int]], tuple[int, int]] = lambda whole: whole,
) -> Stabilising:
    assert shown.steady
    speed = shown.speed
    direct = reads_original(file, final)
    path = original(folder, file) if direct else ready_proxy(folder, file)
    mean = _mean_of_pictures(folder, file, shown, final)
    making = False
    if makes_pictures(shown, file, fps):
        making = True
        run_up = timing.run_up(_making(shown, file, fps), reading.first)
        reading = reading._replace(first=reading.first - run_up)
    offset = timing.clip_time(speed, reading.first / fps)
    mean_filters = ""
    if mean:
        mean_filters = mean.filters(offset)
        offset -= mean.lead(offset)
    start = _start(shown.in_, file, offset, direct)
    size = compose.source_size(folder, file, direct)
    search = steady.search_options(max(size))
    held = None
    if isinstance(shown.steady, Held):
        held = HeldPicture(
            _start(shown.steady.hold, file, 0, direct),
            size,
            shown.steady.enlarge,
        )
    elif making and direct:
        return _steadied_from_pictures_made_once(
            folder,
            file,
            shown.steady,
            reading,
            speed,
            start,
            fps,
            size,
            size_to_make(size),
            mean_filters,
        )
    trace = steady.trace_path(
        folder.state / "cache",
        _name_of_original(file) if direct else path.name,
        start,
        reading,
        speed,
        fps,
        search,
        making,
        held,
        size,
        mean_filters,
    )
    return Stabilising(
        shown.steady,
        reading,
        trace,
        speed,
        fps,
        search,
        size,
        making,
        held,
        mean_filters=mean_filters,
    )


def _between_video(folder: Folder, made_from: list[object]) -> Path:
    return folder.state / "cache/between" / f"{short_fingerprint(made_from, 24)}.mkv"


# Without this and a -color_range, ffmpeg squeezes full-range pictures into 220 levels.
KEEPING_FULL_RANGE = ",scale=out_range=pc"


def _steadied_from_pictures_made_once(
    folder: Folder,
    file: File,
    how: Steadying,
    reading: Reading,
    speed: Speed,
    start: str,
    fps: float,
    whole: tuple[int, int],
    size: tuple[int, int],
    mean_filters: str,
) -> Stabilising:
    retime = timing.retime(speed, reading.first, reading.frames, fps)
    timed = timing.on_reel_frames(retime, fps, making=True, picture_size=size)
    in_normal_colour, _ = compose.converted(folder, file, True, in_eight_bits=True)
    filters = (
        f"{mean_filters}{in_normal_colour}scale={size[0]}:{size[1]}:flags=lanczos,"
        f"{timed.removesuffix(',')}{KEEPING_FULL_RANGE}"
    )
    video = _between_video(folder, [file.id, start, filters, reading.frames])
    made_once = timing.PicturesBetween(
        video,
        original(folder, file),
        start,
        speed,
        filters,
        reading.frames,
        whole,
        size,
        full_range=True,
    )
    trace = steady.trace_path(
        folder.state / "cache", video.name, "0", reading, 1, fps, steady.THOROUGH_SEARCH
    )
    return Stabilising(
        how, reading, trace, 1, fps, steady.THOROUGH_SEARCH, size, made_once=made_once
    )


def draws_with_text_engine(cut: Revision) -> bool:
    return making_of.draws_text(cut) or any(
        transitions.draws_text(clip.then.transition) for clip in cut.clips
    )


def _require_render_tools(cut: Revision) -> None:
    required_tools("ffmpeg", "ffprobe")
    if draws_with_text_engine(cut):
        text_engine.tools()


class _Piece(NamedTuple):
    first: int
    frames: int
    skip: int
    run_up: int = 0
    whole_shot: range | None = None
    after_a_join: bool = False


class _ReelPlan(NamedTuple):
    shoot: "Shoot"
    counts: list[int]
    borders: list[int]
    windows: dict[int, Joined]
    warnings: list[str]

    def shot_span(self, number: int) -> _Piece:
        before = self.windows.get(number - 1)
        after = self.windows.get(number)
        skip = before.after if before else 0
        shown = self.counts[number] - skip - (after.before if after else 0)
        return _Piece(self.borders[number] + skip, shown, skip)

    def pieces_of_shot(self, number: int) -> list[_Piece]:
        span = self.shot_span(number)
        first, shown = span.first, span.frames
        if not self.is_drawn_in_parts(number):
            return [
                _Piece(first + done, frames, span.skip + done)
                for done, frames in _pieces_of_shot(
                    shown, self.has_reversed_footage(number)
                )
            ]
        part = _frames_of_a_part(self.shoot.style.fps)
        grid = range(part, shown - part // 2 + 1, part)
        begun = {0: first}
        for start in grid:
            begins = self.begins_drawing_at(number, first + start)
            if begins is not None:
                begun[start] = begins
        return [
            _Piece(
                first + start,
                stop - start,
                span.skip + start,
                first + start - begun[start],
                range(first, first + shown),
                start > 0,
            )
            for start, stop in pairwise([*begun, shown])
        ]

    def is_drawn_in_parts(self, number: int) -> bool:
        span = self.shot_span(number)
        return (
            not self.shoot.final
            and 2 * span.frames >= 3 * _frames_of_a_part(self.shoot.style.fps)
            and not self.has_reversed_footage(number)
            and not self.shoot.cut.clips[number].steady
            and not self.reads_finished_shots()
            and not _inset_slowed_as_it_is_drawn(
                self.shoot.layers, span.first, span.frames
            )
        )

    def begins_drawing_at(self, number: int, frame: int) -> int | None:
        fps = self.shoot.style.fps
        shot_first = self.shot_span(number).first
        in_drawing_order = sorted(
            self.shoot.uses, key=lambda use: not _is_under_insets(use)
        )
        begins = frame
        for use in reversed(in_drawing_order):
            covered = effects.frames_between(use.from_, use.to, fps)
            if effects.overlap(covered, range(begins, frame + 1)):
                run_up = effects.run_up_of(use, fps) or 0
                begins = max(shot_first, begins - run_up)
        begins = max(shot_first, begins - self.warm_up_frames(number, begins))
        if self._is_inside_an_effect_drawn_whole(begins, frame - 1, frame):
            return None
        return begins

    def begins_drawing_still_at(
        self, number: int, piece: _Piece, frame: int
    ) -> int | None:
        shot_first = self.shot_span(number).first
        if not self.shoot.looks_back(frame):
            return max(shot_first, frame - self.warm_up_frames(number, frame))
        if piece.whole_shot is None:
            return None
        return self.begins_drawing_at(number, frame)

    def _is_inside_an_effect_drawn_whole(self, *frames: int) -> bool:
        fps = self.shoot.style.fps
        for use in self.shoot.uses:
            if effects.run_up_of(use, fps) is None:
                covered = effects.frames_between(use.from_, use.to, fps)
                if any(covered.start < each < covered.stop for each in frames):
                    return True
        return False

    def has_reversed_footage(self, number: int) -> bool:
        span = self.shot_span(number)
        return self.shoot.cut.clips[number].reverse or _reversed_inset_over(
            self.shoot.layers, span.first, span.frames
        )

    def piece(self, number: int, piece: _Piece) -> transitions.Finished:
        return transitions.Finished(self.shoot.shot(number, *piece), piece.frames)

    def window_frames(self, number: int) -> range:
        first = self.borders[number] + self.counts[number] - self.windows[number].before
        return range(first, first + self.windows[number].frames)

    def warm_up_frames(self, number: int, frame: int) -> int:
        shoot = self.shoot
        insets_on = (on.layer.inset for on in compose.placed(shoot.layers, frame, 1))
        shown: list[Clip | Inset] = [shoot.cut.clips[number], *insets_on]
        return max(
            _frames_to_pick_the_same_picture(
                each, shoot.files[each.file], shoot.style.fps
            )
            for each in shown
        )

    def piece_count(self) -> int:
        shots = range(len(self.shoot.cut.clips))
        return sum(len(self.pieces_of_shot(n)) for n in shots) + len(self.windows)

    def shots_up_to(self, number: int) -> tuple[transitions.Finished, ...]:
        finished = []
        for earlier in range(number):
            pieces = self.pieces_of_shot(earlier)
            finished += [self.piece(earlier, e) for e in pieces[len(pieces) // 2 :][:1]]
        own = self.pieces_of_shot(number)
        return (*finished, *(self.piece(number, each) for each in own[-1:]))

    def reads_finished_shots(self) -> bool:
        joins = (self.shoot.cut.clips[number].then for number in self.windows)
        return any(transitions.reads_earlier_shots(each.transition) for each in joins)

    def window_segment(self, number: int, make: SegmentMaker | None = None) -> Path:
        name = self.shoot.cut.clips[number].then.transition
        read = transitions.reads_earlier_shots(name)
        return self.shoot.window(
            number,
            self.windows[number],
            self.window_frames(number).start,
            self.counts[number],
            self.shots_up_to(number) if read else (),
            make,
        )


def _reel_plan(folder: Folder, cut: Revision, name: str, *, final: bool) -> _ReelPlan:
    files = _files_of_cut(folder, cut)
    found = presets(folder)
    style = found.formats[name]
    planned = _plan(found, name, cut, files, final=final)
    width, height, mode = planned.width, planned.height, planned.mode
    warnings: list[str] = []
    if planned.upscale and planned.upscale > 1:
        warnings.append(
            _Softer(
                f"{name} is {planned.upscale:.1f} times larger than the part of the "
                "clips that it shows, so it looks softer than they do."
            )
        )
    bitrate = style.bitrate_mbps if final else found.draft.bitrate_mbps

    counts, borders = shot_frames(cut.clips, style.fps)
    cache = folder.state / "cache/effects"
    total_frames = sum(counts)
    _refuse_overlays_without_files(cut, files, style.fps, total_frames)
    for number, use in enumerate(cut.effects, 1):
        if magpie.left_out(use, found):
            continue
        covered = effects.frames_between(use.from_, use.to, style.fps)
        if covered.start >= total_frames:
            warnings.append(
                f"Effect {number}, {use.effect} is left out: it starts after the reel "
                "ends."
            )
        elif covered.stop > total_frames:
            warnings.append(
                f"Effect {number}, {use.effect} is cut short at {total_frames / style.fps:.2f} s."
            )
    layers = [
        _with_stabilising(
            folder,
            final,
            _with_playback(
                folder, final, layer, cut, (width, height), name, mode, style.fps
            ),
            style.fps,
        )
        for layer in compose.layers_of(
            cut.insets, files, style.fps, total_frames, warnings
        )
    ]
    warnings += [
        f"Inset {layer.number} is too slow for the {style.fps:g} pictures per second "
        f"of {name}, so pmag makes the pictures in between. Look for "
        "smears where something moves fast."
        for layer in layers
        if layer.playback.making_run_up
    ]
    if not final:
        layers = [_with_pictures_between(folder, each, style.fps) for each in layers]
    for clip in cut.clips:
        file = files[clip.file]
        assert file.video
        if clip.then.transition == "open_along_lines" and not clip.freeze:
            warnings.append(
                f"Clip {clip.slot} moves, and the lines of open_along_lines don't "
                "follow it. Give it freeze, unless the camera and the thing stand still."
            )
        if makes_pictures(clip, file, style.fps):
            warnings.append(
                f"Clip {clip.slot} is too slow for the {style.fps:g} pictures per second "
                f"of {name}, so pmag makes the pictures in between. Look for "
                "smears where something moves fast."
            )
        elif too_slow(clip, file, style.fps):
            warnings.append(
                f"Clip {clip.slot} is too slow for the {style.fps:g} pictures per second "
                f"of {name}, so some are shown twice."
            )
    footage = {id: each.video.duration for id, each in files.items() if each.video}
    windows, refused = plan(cut.clips, counts, style.fps, footage)
    warnings += [f"{problem}. A cut is used instead." for problem in refused]
    warnings += _moves_the_lines_do_not_follow(
        cut.clips, counts, windows, (width, height), style.fps
    )
    warnings += [
        f"{problem}. The rest of it is left out."
        for problem in in_shot_problems(
            cut.insets, cut.clips, counts, windows, style.fps
        )
    ]
    layers = [
        _carried_by_its_shot(layer, cut.clips, counts, windows) for layer in layers
    ]
    drawn = _drawn_effects(cut, found, style.fps)
    astray = object_problems(drawn, counts, windows, style.fps)
    astray += behind_problems(cut.collages, counts, windows, style.fps)
    if astray:
        raise UserError("; ".join(astray))
    if problem := last_shot_problem(cut.clips[-1]):
        warnings.append(f"{problem}. A cut is used instead.")
    uses = [*drawn, *_dip_out(cut.clips[-1], counts[-1], total_frames, style.fps)]
    readings = [_reading(n, cut.clips, counts, windows) for n in range(len(cut.clips))]
    shoot = Shoot(
        folder,
        cut,
        name,
        style,
        (width, height),
        mode,
        final,
        cache,
        files,
        bitrate,
        uses,
        layers,
        readings,
    )
    return _ReelPlan(shoot, counts, borders, windows, warnings)


def _segments_of_the_reel(
    reel_plan: _ReelPlan, make: SegmentMaker | None
) -> list[Path]:
    parts: list[_Part[Path]] = []
    for number in range(len(reel_plan.shoot.cut.clips)):
        parts += [
            _Part(partial(reel_plan.shoot.shot, number, *each, make=make), each.frames)
            for each in reel_plan.pieces_of_shot(number)
        ]
        if number in reel_plan.windows:
            window = partial(reel_plan.window_segment, number, make)
            parts.append(_Part(window, len(reel_plan.window_frames(number))))
    with _naming_every_missing_cut_out() as going_on_past_cut_outs:
        return _all_prepared(parts, going_on_past_cut_outs)


class _Part[Made](NamedTuple):
    prepare: Callable[[], Made]
    frames: int


class _Prepared[Made](NamedTuple):
    made: Made
    unjudged: dict[str, Unjudged]


class _Places(NamedTuple):
    preparing: Semaphore
    cutting_out: Semaphore


# A cut-out can be taken from a longer one that was judged good, and then its edge differs a
# little from one made by itself. So where such a longer one has to be made again, the parts
# make their cut-outs in the order of the reel.
@contextmanager
def _turn_at_cut_outs[Made](
    number: int,
    preparing: Mapping[int, Future[_Prepared[Made]]],
    places: _Places,
    budget: MachineBudget,
    folder: Folder,
) -> Iterator[None]:
    places.preparing.release()
    try:
        if cutout_checks.some_judged_good_is_gone(folder):
            wait(preparing[earlier] for earlier in range(number))
        with places.cutting_out:
            budget.refuse_if_ending()
            yield
    finally:
        places.preparing.acquire()


def _prepared[Made](
    prepare: Callable[[], Made],
    number: int,
    preparing: Mapping[int, Future[_Prepared[Made]]],
    places: _Places,
    budget: MachineBudget,
) -> _Prepared[Made]:
    turn = partial(_turn_at_cut_outs, number, preparing, places, budget)
    with places.preparing, made_in_turn(turn) as unjudged:
        budget.refuse_if_ending()
        try:
            return _Prepared(prepare(), unjudged)
        except CutoutNotReady:
            raise
        except BaseException:
            budget.close()
            raise


def _failure_that_ended[Made](
    preparing: Sequence[Future[_Prepared[Made]]],
) -> BaseException | None:
    errors = [each.exception() for each in preparing]
    after_effects = (NotStarted, CutoutNotReady)
    return next((e for e in errors if e and not isinstance(e, after_effects)), None)


def _made_noting_unjudged[Made](preparing: Future[_Prepared[Made]]) -> Made:
    prepared = preparing.result()
    note_unjudged(prepared.unjudged)
    return prepared.made


@contextmanager
def _prepared_at_once[Made](
    parts: Sequence[_Part[Made]],
) -> Iterator[list[Callable[[], Made]]]:
    budget = budget_in_use.get()
    if not budget:
        yield [each.prepare for each in parts]
        return
    processors = processors_of_this_machine()
    one_is_read_while_the_others_are_cut_out = 1
    cut_outs_at_once = processors // cores_of_this_machine()
    places = _Places(
        Semaphore(0),
        Semaphore(cut_outs_at_once + one_is_read_while_the_others_are_cut_out),
    )
    with ThreadPoolExecutor(max(1, len(parts))) as threads:
        preparing: dict[int, Future[_Prepared[Made]]] = {}
        longest_first = sorted(
            range(len(parts)), key=lambda number: -parts[number].frames
        )
        try:
            for number in longest_first:
                preparing[number] = threads.submit(
                    copy_context().run,
                    _prepared,
                    parts[number].prepare,
                    number,
                    preparing,
                    places,
                    budget,
                )
            places.preparing.release(processors)
            yield [
                partial(_made_noting_unjudged, preparing[number])
                for number in range(len(parts))
            ]
        except BaseException as error:
            if not isinstance(error, Exception) and (stopped := tools.stop.get()):
                stopped.set()
            budget.close()
            places.preparing.release(processors)
            threads.shutdown()
            in_reel_order = [preparing[number] for number in sorted(preparing)]
            if isinstance(error, NotStarted) and (
                failure := _failure_that_ended(in_reel_order)
            ):
                raise failure from None
            raise


@contextmanager
def _naming_every_missing_cut_out() -> Iterator[
    Callable[[], AbstractContextManager[None]]
]:
    not_ready: dict[str, None] = {}

    @contextmanager
    def going_on_past_cut_outs() -> Iterator[None]:
        try:
            yield
        except CutoutNotReady as error:
            not_ready.update(dict.fromkeys(str(error).splitlines()))

    yield going_on_past_cut_outs
    if not_ready:
        by_itself = "pmag draft makes the missing cut-outs by itself."
        raise CutoutNotReady("\n".join([*not_ready, by_itself]))


def _all_prepared[Made](
    parts: Sequence[_Part[Made]],
    going_on_past_cut_outs: Callable[[], AbstractContextManager[None]],
) -> list[Made]:
    made = []
    with _prepared_at_once(parts) as prepared:
        for made_of in prepared:
            with going_on_past_cut_outs():
                made.append(made_of())
    return made


class Still(NamedTuple):
    video: Path
    frame: int


def reel_frames(
    folder: Folder,
    cut: Revision,
    name: str,
    frames: Sequence[int],
    *,
    shared_with_drafts: bool = False,
) -> dict[int, Still]:
    _require_render_tools(cut)
    reel_plan = _reel_plan(folder, cut, name, final=False)
    wanted = sorted(set(frames))
    parts: list[_Part[dict[int, Still]]] = []
    found: dict[int, Still] = {}
    with (
        _naming_every_missing_cut_out() as going_on_past_cut_outs,
        _segments_in_parallel(folder) as make,
    ):
        for number in range(len(cut.clips)):
            for piece in reel_plan.pieces_of_shot(number):
                span = range(piece.first, piece.first + piece.frames)
                if here := [frame for frame in wanted if frame in span]:
                    stills = partial(
                        _stills_of_piece,
                        reel_plan,
                        number,
                        piece,
                        here,
                        make,
                        shared_with_drafts,
                    )
                    parts.append(_Part(stills, piece.frames))
            if number in reel_plan.windows:
                span = reel_plan.window_frames(number)
                if here := [frame for frame in wanted if frame in span]:
                    stills = partial(_stills_of_window, reel_plan, number, here, make)
                    parts.append(_Part(stills, len(span)))
        for stills_of_part in _all_prepared(parts, going_on_past_cut_outs):
            found |= stills_of_part
    return found


FAILURES_AFTER_A_LONG_WAIT = (Busy, Stalled, health.ShortOfMemory)


def reel_frames_shared_with_drafts(
    folder: Folder, cut: Revision, name: str, frames: Sequence[int]
) -> dict[int, Still]:
    try:
        return reel_frames(folder, cut, name, frames, shared_with_drafts=True)
    except FAILURES_AFTER_A_LONG_WAIT:
        raise
    except UserError:
        return reel_frames(folder, cut, name, frames)


# On four cloud processors, an ffmpeg for one still of a draft took as long as 10 to 45
# frames of a whole shot, and the next draft uses a whole shot again.
FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL = 45


def _no_cut_outs_for_other_moments(_: Folder) -> AbstractContextManager[None]:
    raise NotMadeYet


def _is_as_quick_as_stills(frames: int, stills: int) -> bool:
    return frames <= stills * FRAMES_THAT_TAKE_AS_LONG_AS_A_STILL


def _whole_piece(
    reel_plan: _ReelPlan, number: int, piece: _Piece, stills: int, make: SegmentMaker
) -> Path | None:
    shot = partial(reel_plan.shoot.shot, number, *piece)
    is_as_quick = _is_as_quick_as_stills(piece.frames, stills)
    try:
        with made_in_turn(_no_cut_outs_for_other_moments) as unjudged:
            if is_as_quick:
                segment = shot(make=make)
            else:
                with only_what_is_made():
                    segment = shot()
    except (NotMadeYet, UserError):
        return None
    note_unjudged(unjudged)
    return segment


def _stills_of_window(
    reel_plan: _ReelPlan, number: int, wanted: list[int], make: SegmentMaker
) -> dict[int, Still]:
    video = reel_plan.window_segment(number, make)
    first = reel_plan.window_frames(number).start
    return {frame: Still(video, frame - first) for frame in wanted}


def _stills_of_piece(
    reel_plan: _ReelPlan,
    number: int,
    piece: _Piece,
    wanted: list[int],
    make: SegmentMaker,
    shared_with_drafts: bool,
) -> dict[int, Still]:
    shoot = reel_plan.shoot
    video = None
    if reel_plan.has_reversed_footage(number):
        video = shoot.shot(number, *piece, make=make)
    elif shared_with_drafts:
        video = _whole_piece(reel_plan, number, piece, len(wanted), make)
    if video:
        return {frame: Still(video, frame - piece.first) for frame in wanted}
    found = {}
    begins_at = {
        frame: reel_plan.begins_drawing_still_at(number, piece, frame)
        for frame in wanted
    }
    looking_back = [frame for frame in wanted if shoot.looks_back(frame)]
    if looking_back:
        length = looking_back[-1] - piece.first + 1
        if _is_as_quick_as_stills(length, len(looking_back)) or any(
            begins_at[each] is None for each in looking_back
        ):
            video = shoot.shot(number, *piece._replace(frames=length), make=make)
            found = {f: Still(video, f - piece.first) for f in looking_back}
    for frame in wanted:
        begins = begins_at[frame]
        if frame not in found and begins is not None:
            early = frame - begins
            skip = piece.skip + begins - piece.first
            video = shoot.shot(
                number, begins, early + 1, skip, whole_shot=piece.whole_shot, make=make
            )
            found[frame] = Still(video, early)
    return found


def _moves_the_lines_do_not_follow(
    clips: list[Clip],
    counts: list[int],
    windows: dict[int, Joined],
    size: tuple[int, int],
    fps: float,
) -> list[str]:
    warnings = []
    for border, joined in windows.items():
        clip = clips[border]
        if clip.then.transition != "open_along_lines" or not clip.freeze:
            continue
        first = counts[border] - joined.before
        during = range(first, first + joined.frames)
        if moving := moves.moving(clip.moves, size, fps, during):
            warnings.append(
                f"Clip {clip.slot} is held, but {' and '.join(moving)} moves it in "
                "the join of open_along_lines, and the lines don't follow. Drop the "
                "move or end it before the join."
            )
    return warnings


def _reel_frames_a_picture(shown: Clip | Inset, file: File, fps: float) -> float:
    assert file.video
    return fps / (file.video.fps * timing.slowest(shown.speed))


def _mean_of_pictures(
    folder: Folder, file: File, shown: Clip | Inset, final: bool
) -> timing.MeanOfPictures | None:
    return flicker.mean_of_pictures(
        folder, file, shown.in_, shown.out, final, shown.remove_flicker
    )


def _making(shown: Clip | Inset, file: File, fps: float) -> Playback:
    if not makes_pictures(shown, file, fps):
        return shown.playback
    frames = _reel_frames_a_picture(shown, file, fps)
    speed_before_in = -timing.clip_time(shown.speed, -1)
    return shown.playback._replace(
        making_run_up=math.ceil(timing.PICTURES_OF_RUN_UP * frames),
        frames_before_in=math.ceil(shown.in_ / speed_before_in * fps),
    )


def _frames_to_pick_the_same_picture(
    shown: Clip | Inset, file: File, fps: float
) -> int:
    # ffmpeg's fps filter gives each frame the source picture nearest in time, which
    # can be up to half a frame early. A jump straight to the frame starts after it,
    # so the render starts one source picture, less that half, before the frame.
    return max(1, math.ceil(_reel_frames_a_picture(shown, file, fps) - 0.5))


# Peaks measured with /usr/bin/time on four processors, on finals into 1080x1920. ffmpeg
# 6.1: 0.8 GiB for a shot from a 4K HLG clip, and 1.8 and 2.2 GiB for slowed shots that
# made pictures of 1080x1920 and 1456x2240. ffmpeg 8.0: 2.4 GiB for a clip of 6240x4160,
# and 2.4 to 3.4 GiB for two to ten clips on top of each other.
FFMPEG_BYTES = 400 * 1024**2
BYTES_A_SOURCE_PIXEL = 80
BYTES_A_CLIP_ON_TOP = 500 * 1024**2
BYTES_A_MADE_PIXEL = 500
# On a 10-bit 4K clip a mean of 15 pictures took 0.7 GiB more than the clip alone.
BYTES_AN_AVERAGED_PIXEL = 6
# On 720p drafts with cut-outs drawn four times larger than their clip, with a shadow: 4.2
# to 7.5 GiB.
BYTES_AN_ENLARGED_PIXEL = 250
DRAWN_SIZE = re.compile(r"zscale=w=(\d+):h=(\d+)")
# On four cloud processors, four ffmpegs made the 64 pictures of a 720p shot in 12 s and one
# in 36 s. Each takes about 0.6 GB, so more than eight would take most of a machine's memory.
MOST_MAKERS = 8
PICTURES_A_MAKER = 4
LOSSLESS = ("-c:v", "ffv1", "-g", "1")
# On four cloud processors, the ffmpeg of a draft's shot kept 1.2 to 2 of them busy.
PROCESSORS_A_SHOT = 2
PROCESSORS_A_CELL = 1
# On 101 to 109 opened films an ffmpeg took 1.7 to 1.8 GB, on 142 to 158 it took 2.7 GB.
BYTES_A_FILM_OPENED = 10 * 1024**2
# One picture held, on four processors with ffmpeg 6.1: a soft edge of 330x264 took 2.8 MiB
# and a frozen window 4 MiB. At 640x640 they took 7.3 and 11 MiB, at 1280x1280 27 and 41.
BYTES_A_PICTURE_OPENED = 6 * 1024**2
BYTES_A_PICTURE_PIXEL = 35
# A turned or zoomed window is padded to a larger canvas and turned there. A frozen one of
# 1800x115 at 45 degrees took 71 MiB, of 420x420 13.6, and 120 of 80x1150 took 3885.
BYTES_A_PADDED_PIXEL = 50
PADDED_SIZE = re.compile(r"pad=w=(\d+):h=(\d+)")


def memory_needed(sources: Sequence[tuple[int, int]], filters: Sequence[str]) -> int:
    read = sum(map(math.prod, sources))
    made = _pixels_named(timing.MADE_SIZE, filters)
    averaged = max(
        (int(n) for text in filters for n in timing.PICTURES_IN_MEAN.findall(text)),
        default=0,
    )
    enlarged = max(0, _pixels_named(DRAWN_SIZE, filters) - read)
    return (
        FFMPEG_BYTES
        + BYTES_A_SOURCE_PIXEL * read
        + BYTES_A_CLIP_ON_TOP * max(0, len(sources) - 1)
        + BYTES_A_MADE_PIXEL * made
        + BYTES_AN_AVERAGED_PIXEL * averaged * read
        + BYTES_AN_ENLARGED_PIXEL * enlarged
        + BYTES_A_PADDED_PIXEL * _pixels_named(PADDED_SIZE, filters)
        + sum(
            _bytes_to_open(chain)
            for text in filters
            for chain in text.split(";")
            if "movie=" in chain
        )
    )


def _bytes_to_open(chain: str) -> int:
    pixels = _pixels_named(STATED_SIZE, [chain])
    if HELD_PICTURE in chain and pixels:
        return max(BYTES_A_PICTURE_OPENED, BYTES_A_PICTURE_PIXEL * pixels)
    return BYTES_A_FILM_OPENED * chain.count("movie=")


def _pixels_named(size: re.Pattern[str], filters: Sequence[str]) -> int:
    return sum(
        int(width) * int(height)
        for text in filters
        for width, height in size.findall(text)
    )


_clips_read_now: ContextVar[Sequence[ClipRead]] = ContextVar(
    "clips_read_now", default=()
)


def _not_counted() -> None:
    pass


def _make_and_count(
    one_made: Callable[[], None],
    make_what_it_reads: Callable[[], None],
    folder: Folder,
    made: str,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
) -> Path:
    output = _make_after(make_what_it_reads, folder, made, sources, options, timeout)
    one_made()
    return output


def _count_if_made(one_made: Callable[[], None], rendering: Future[Path]) -> None:
    if not rendering.cancelled() and not rendering.exception():
        one_made()


@contextmanager
def _segments_in_parallel(
    folder: Folder, one_made: Callable[[], None] = _not_counted
) -> Iterator[SegmentMaker]:
    settings = folder_settings(folder).health
    started: dict[Path, Future[Path]] = {}
    starting = Lock()
    stopped = tools.stop.get() or Event()
    outer_stop = tools.stop.set(stopped)
    budget = MachineBudget(
        budget_of_this_machine(settings.renders_at_once), processors_of_this_machine()
    )
    outer_budget = budget_in_use.set(budget)
    with ThreadPoolExecutor(processors_of_this_machine()) as threads:

        def make(
            make_what_it_reads: Callable[[], None],
            folder: Folder,
            made: str,
            sources: list[tuple[Path, str, Speed]],
            options: list[str],
            timeout: float,
        ) -> Path:
            output = _segment_file(folder, made)
            with starting:
                if output not in started:
                    health.require_room(settings)
                    started[output] = threads.submit(
                        copy_context().run,
                        _make_after,
                        make_what_it_reads,
                        folder,
                        made,
                        sources,
                        options,
                        timeout,
                    )
            started[output].add_done_callback(partial(_count_if_made, one_made))
            return output

        try:
            yield make
            for each in started.values():
                each.result()
        except BaseException as error:
            # Ctrl-C also ends the running ffmpegs, and without this each worker would
            # take that for a failure and render its shot again.
            if not isinstance(error, Exception):
                stopped.set()
            budget.close()
            threads.shutdown(cancel_futures=True)
            raise
        finally:
            budget_in_use.reset(outer_budget)
            tools.stop.reset(outer_stop)


def followed(
    shown: Clip | Inset,
    file: File,
    shape: float,
    crop: Crop | None,
    mode: Mode,
    cut: Revision,
) -> FollowPath:
    if shown.freeze:
        return ()
    assert file.video
    framing = cut.settings.framing
    return follow_path(
        file.video,
        shape,
        shown.track,
        crop,
        mode,
        smoothing=framing.follow_smoothing,
        limit=framing.follow_speed,
        speed=shown.speed,
        start=shown.in_,
        footage=shown.out - shown.in_ if shown.reverse else None,
    )


def _with_playback(
    folder: Folder,
    final: bool,
    layer: compose.Layer,
    cut: Revision,
    frame: tuple[int, int],
    name: str,
    shot_mode: Mode,
    fps: float,
) -> compose.Layer:
    inset = layer.inset
    width, height = (
        frame if inset.window else box_pixels(inset, frame, inset.box.drawn_scale())
    )
    mode = shot_mode if inset.window else "fill"
    path = followed(inset, layer.file, width / height, inset.crops.get(name), mode, cut)
    if path and inset.matte:
        mattes.refuse_following(inset.matte.matte)
    mean = _mean_of_pictures(folder, layer.file, inset, final)
    playback = _making(inset, layer.file, fps)._replace(follow=path, mean=mean)
    return layer._replace(playback=playback)


def _pictures_made_once(
    folder: Folder,
    file: File,
    in_: float,
    speed: Speed,
    playback: Playback,
    reading: Reading,
    footage: float,
    fps: float,
) -> tuple[Playback, timing.PicturesBetween]:
    span = reading.first, reading.frames
    seek = compose.seek(playback, span, fps, footage)
    fed = compose.Fed(in_, file, seek, speed)
    (path, start, speed), name = _source_of(folder, fed, final=False)
    run_up = timing.run_up(playback, reading.first)
    picture_size = compose.source_size(folder, file, original=False)
    timed = compose.averaged(playback, span, fps, run_up)
    timed += compose.played(playback, span, fps, run_up, picture_size)
    filters = timed.removesuffix(",")
    between = timing.PicturesBetween(
        _between_video(folder, [name, filters, reading.frames]),
        path,
        start,
        speed,
        filters,
        reading.frames,
        picture_size,
        picture_size,
    )
    playback = playback._replace(making_run_up=0, between_starts_at=reading.first)
    return playback, between


def _with_pictures_between(
    folder: Folder, layer: compose.Layer, fps: float
) -> compose.Layer:
    inset = layer.inset
    if inset.steady or inset.paint or not layer.playback.making_run_up:
        return layer
    cut_by_its_picture = any(
        mattes.made_from_the_picture(mask.matte) for mask in inset.mattes
    )
    if inset.fill and not cut_by_its_picture:
        return layer
    playback, between = _pictures_made_once(
        folder,
        layer.file,
        inset.in_,
        inset.speed,
        layer.playback,
        Reading(0, layer.stop - layer.first),
        inset.out - inset.in_,
        fps,
    )
    return layer._replace(playback=playback, between=between)


def _carried_by_its_shot(
    layer: compose.Layer,
    clips: list[Clip],
    counts: list[int],
    windows: dict[int, Joined],
) -> compose.Layer:
    if not layer.inset.in_shot:
        return layer
    return layer._replace(carried_by=carrying_shot(layer.inset, clips, counts, windows))


def _with_stabilising(
    folder: Folder, final: bool, layer: compose.Layer, fps: float
) -> compose.Layer:
    inset = layer.inset
    if inset.steady is None:
        return layer
    reading = Reading(0, layer.stop - layer.first)
    made = _stabilising(folder, final, layer.file, inset, reading, fps)
    return layer._replace(stabilising=made)


class WindowShot(NamedTuple):
    clip: Clip
    offset: int
    played: int
    label: str
    hold: str
    stabilising: Stabilising | None


def _reversed_inset_over(layers: list[compose.Layer], first: int, frames: int) -> bool:
    return any(on.layer.inset.reverse for on in compose.placed(layers, first, frames))


def _frames_between_keyframes(fps: float) -> int:
    return round(fps * 2)


def _frames_of_a_part(fps: float) -> int:
    return KEYFRAME_INTERVALS_OF_A_PART * _frames_between_keyframes(fps)


def _inset_slowed_as_it_is_drawn(
    layers: list[compose.Layer], first: int, frames: int
) -> bool:
    return any(
        on.layer.playback.making_run_up for on in compose.placed(layers, first, frames)
    )


def _pieces_of_shot(frames: int, has_reversed_footage: bool) -> list[tuple[int, int]]:
    step = REVERSED_PIECE_FRAMES if has_reversed_footage else max(1, frames)
    return [(done, min(step, frames - done)) for done in range(0, frames, step)]


def draft_reel(folder: Folder, cut: Revision) -> mix.Reel:
    found = presets(folder)
    names = cut.settings.formats or found.defaults.formats
    check_formats(found, names)
    fps = found.formats[names[0]].fps
    return _mix_reel(folder, cut, song_path(folder), _files_of_cut(folder, cut), fps)


def _mix_reel(
    folder: Folder, cut: Revision, song: Path, files: dict[str, File], fps: float
) -> mix.Reel:
    counts, borders = shot_frames(cut.clips, fps)
    spans = [(first / fps, end / fps) for first, end in pairwise(borders)]
    return mix.Reel(folder, song, files, spans, sum(counts) / fps, fps)


def _files_of_cut(folder: Folder, cut: Revision) -> dict[str, File]:
    files = {file.id: file for file in clips(folder)}
    gone = [clip.shot for clip in cut.clips if clip.file not in files]
    if gone:
        raise UserError(
            f"The files of {', '.join(gone)} are gone. Fix: put them back, or: "
            "pmag assemble"
        )
    return files


def _refuse_overlays_without_files(
    cut: Revision, files: dict[str, File], fps: float, total_frames: int
) -> None:
    insets, collages = uses_left_out(
        cut.insets, cut.collages, used_parts(cut).keys() - files.keys()
    )

    def is_seen(overlay: Inset | collage.Collage) -> bool:
        return frame_at(overlay.from_, fps) < total_frames

    gone = [f"inset {n}" for n in insets if is_seen(cut.insets[n - 1])]
    gone += [f"collage {n}" for n in collages if is_seen(cut.collages[n - 1])]
    if gone:
        raise UserError(
            f"The files of {', '.join(gone)} are gone. Fix: put them back, or leave "
            "them out of the insets and collages that you give to pmag build"
        )


class PlannedSize(State):
    format: str
    width: int
    height: int
    mode: Mode
    upscale: float | None


def _plan(
    found: Presets,
    name: str,
    cut: Revision,
    files: dict[str, File],
    *,
    final: bool,
) -> PlannedSize:
    style = found.formats[name]
    mode = style.mode or cut.settings.framing.default_mode
    if not final:
        width, height = _size(style, found.draft.long_edge)
        return PlannedSize(
            format=name, width=width, height=height, mode=mode, upscale=None
        )
    shown = _shown_parts(style, name, cut.clips, files, mode)
    width, height, upscale = frame_size(style, shown)
    placed = _enlargements(
        (width, height),
        name,
        style.fps,
        mode,
        files,
        cut.clips,
        [],
        [],
        cut.settings.framing,
    )
    upscale = min(upscale, max((each.before_moves for each in placed), default=0.0))
    return PlannedSize(
        format=name, width=width, height=height, mode=mode, upscale=upscale
    )


def _shown_parts(
    style: Format, name: str, shots: list[Clip], files: dict[str, File], mode: Mode
) -> list[tuple[File, Box]]:
    across, down = style.shape()
    return [
        (file, view(file.video, across / down, c.subject, c.crops.get(name), mode))
        for c in shots
        if (file := files[c.file]).video
    ]


# Sizes are rounded to even numbers, which alone can put a shot just over the limit.
ROUNDING_OVER_THE_LIMIT = 1.005
FRAMES_PER_LOOK = 3
LOOK_LONG_EDGE = 240


class SoftZooms(NamedTuple):
    text: str
    shots: list[int]


class _Enlarged(NamedTuple):
    kind: str
    number: int
    before_moves: float
    zoom: float

    @property
    def times(self) -> float:
        return self.before_moves * self.zoom


class _FormatFrame(NamedTuple):
    name: str
    style: Format
    mode: Mode
    size: tuple[int, int]


def _format_frames(
    folder: Folder,
    shots: list[Clip],
    files: dict[str, File],
    settings: ProjectSettings,
) -> Iterator[_FormatFrame]:
    found = presets(folder)
    here = [clip for clip in shots if clip.file in files]
    for name in settings.formats or found.defaults.formats:
        if name not in found.formats or not here:
            continue
        style = found.formats[name]
        mode = style.mode or settings.framing.default_mode
        width, height, _ = frame_size(
            style, _shown_parts(style, name, here, files, mode)
        )
        yield _FormatFrame(name, style, mode, (width, height))


def oversized_cells(
    folder: Folder,
    shots: list[Clip],
    collages: list[collage.Collage],
    settings: ProjectSettings,
) -> list[str]:
    files = {file.id: file for file in clips(folder)}
    problems: dict[tuple[int, int], str] = {}
    for name, style, _, frame in _format_frames(folder, shots, files, settings):
        for number, shown in enumerate(collages, 1):
            for place, cell in enumerate(shown.cells, 1):
                made = collage.made_pixels(shown, cell, frame, style.fps)
                if collage.too_big_to_make(made, frame):
                    problems.setdefault(
                        (number, place),
                        f"Collage {number} cell {place}: in {name} it would be made "
                        f"at {made.width}x{made.height} pixels, too big for a "
                        f"{frame[0]}x{frame[1]} frame. Fix: a smaller box or area, "
                        + (
                            "a smaller grows, or an earlier until"
                            if shown.grows
                            else "or a smaller scale"
                        ),
                    )
    return list(problems.values())


def soft_zooms(
    folder: Folder,
    shots: list[Clip],
    over: list[Inset],
    collages: list[collage.Collage],
    settings: ProjectSettings,
) -> list[SoftZooms]:
    files = {file.id: file for file in clips(folder)}
    worst: dict[tuple[str, int], tuple[float, _Soft]] = {}
    names = settings.formats or presets(folder).defaults.formats
    for name, style, mode, size in _format_frames(folder, shots, files, settings):
        for each in _enlargements(
            size,
            name,
            style.fps,
            mode,
            files,
            shots,
            over,
            collages,
            settings.framing,
        ):
            excess = each.times / style.max_upscale
            place = each.kind, each.number
            least = worst[place][0] if place in worst else ROUNDING_OVER_THE_LIMIT
            if excess <= least:
                continue
            named = name if len(names) > 1 else None
            worst[place] = excess, _soft(each, named, style.max_upscale)
    soft = [each for _, each in worst.values()]
    return [
        *_one_warning(
            "Zoomed in too far: these look soft even in the final. "
            "Zoom less or use a closer shot.",
            [each for each in soft if each.sharp_zoom is not None],
        ),
        *_one_warning(
            "These look soft even in the final with no zoom move. "
            "Use a closer shot, crop less or pick another format.",
            [each for each in soft if each.sharp_zoom is None],
        ),
    ]


def _enlargements(
    frame: tuple[int, int],
    name: str,
    fps: float,
    mode: Mode,
    files: dict[str, File],
    shots: list[Clip],
    over: list[Inset],
    collages: list[collage.Collage],
    framing: Framing,
) -> Iterator[_Enlarged]:
    def fit_scale(shown: Clip | Inset) -> float:
        return compose.surround_for(shown.crops.get(name), mode, framing).scale

    def enlarged(
        kind: str,
        number: int,
        shown: Clip | Inset | collage.Cell,
        size: tuple[int, int],
        framed: Mode,
        uses: Sequence[moves.Use] = (),
        scale: float = 1,
    ) -> Iterator[_Enlarged]:
        file = files.get(shown.file)
        if not file or not file.video:
            return
        crop = shown.crops.get(name)
        part = view(file.video, size[0] / size[1], shown.subject, crop, framed)
        zoom = moves.largest_zoom(uses, compose.pixels(file, part), fps)
        yield _Enlarged(kind, number, scale * _upscale(*size, [(file, part)]), zoom)

    for number, clip in enumerate(shots, 1):
        yield from enlarged(
            "Shot", number, clip, frame, mode, clip.moves, fit_scale(clip)
        )
    for number, inset in enumerate(over, 1):
        box = box_pixels(inset, frame, inset.box.largest_scale())
        size, framed = (frame, mode) if inset.window else (box, "fill")
        scale = fit_scale(inset) if inset.window else 1
        yield from enlarged("Inset", number, inset, size, framed, inset.moves, scale)
    for number, shown in enumerate(collages, 1):
        for place, cell in enumerate(shown.cells, 1):
            size = collage.even_size(collage.made_pixels(shown, cell, frame, fps))
            if shown.opens and shown.opens.cell == place:
                size = frame
            yield from enlarged(f"Collage {number} cell", place, cell, size, "fill")


class _Soft(NamedTuple):
    kind: str
    number: int
    times: float
    sharp_zoom: float | None
    format: str | None


def _soft(each: _Enlarged, format: str | None, most: float) -> _Soft:
    if each.before_moves > most * ROUNDING_OVER_THE_LIMIT:
        times, sharp_zoom = each.before_moves, None
    else:
        tenths_that_fit = math.floor(most / each.before_moves * 10 + 1e-6)
        times, sharp_zoom = each.times, max(1.0, tenths_that_fit / 10)
    return _Soft(each.kind, each.number, round(times, 2), sharp_zoom, format)


def _one_warning(says: str, soft: list[_Soft]) -> list[SoftZooms]:
    if not soft:
        return []
    alike: dict[tuple[str, float, float | None, str | None], list[int]] = {}
    for kind, number, times, sharp_zoom, format in soft:
        alike.setdefault((kind, times, sharp_zoom, format), []).append(number)
    listed = []
    for (kind, times, sharp_zoom, format), numbers in alike.items():
        plural = "s" if len(numbers) > 1 else ""
        where = f" in {format}" if format else ""
        sharp = "" if sharp_zoom is None else f", sharp up to zoom {sharp_zoom:.1f}"
        listed.append(
            f"{kind}{plural} {and_joined(numbers)}: enlarged {times:g}x{where}{sharp}."
        )
    shots = sorted(each.number for each in soft if each.kind == "Shot")
    return [SoftZooms(" ".join([says, *listed]), shots)]


def frame_options(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    clip: Clip,
    file: File,
    size: tuple[int, int],
    at: Seconds,
    show_mask: bool = False,
) -> list[str]:
    assert file.video
    width, height = size
    crop = clip.crops.get(planned.format)
    part = view(file.video, width / height, clip.subject, crop, planned.mode)
    fps = presets(folder).formats[planned.format].fps
    graded = clip_grading(
        folder,
        clip,
        file,
        cut,
        fps,
        lambda filmed: [filmed.frame_of_still(at, fps)],
        show_mask=show_mask,
    )
    surround = compose.surround_for(crop, planned.mode, cut.settings.framing)
    options = _filters(
        folder,
        file,
        part,
        size,
        fps,
        cut.settings.look,
        False,
        Playback(1, freeze=True),
        (0, 0),
        clip.gamma,
        grading=graded.grading,
        zoned=graded.zoned,
        surround=compose.PLAIN if show_mask else surround,
    )
    return with_long_filters_in_files(folder, options)


def planned_sizes(
    folder: Folder, *, final: bool, cut: Revision | None = None
) -> list[PlannedSize]:
    cut = cut or load_revision(folder)
    found = presets(folder)
    names = cut.settings.formats or found.defaults.formats
    check_formats(found, names)
    files = _files_of_cut(folder, cut)
    return [_plan(found, name, cut, files, final=final) for name in names]


def frame_size(style: Format, shown: list[tuple[File, Box]]) -> tuple[int, int, float]:
    exact = style.exact()
    if exact:
        return *exact, _upscale(*exact, shown)
    long_edge = style.long_edge
    if not isinstance(long_edge, int):
        return largest_without_enlarging(style, shown)
    width, height = _size(style, long_edge)
    upscale = _upscale(width, height, shown)
    if upscale > style.max_upscale:
        width, height = _size(style, long_edge * style.max_upscale / upscale)
        upscale = style.max_upscale
    return width, height, upscale


def _upscale(width: float, height: float, shown: list[tuple[File, Box]]) -> float:
    upscale = 0.0
    for file, part in shown:
        across, down = compose.pixels(file, part)
        upscale = max(upscale, min(width / across, height / down))
    return upscale


def largest_without_enlarging(
    style: Format, shown: list[tuple[File, Box]]
) -> tuple[int, int, float]:
    across, down = style.shape()
    long_over_short = max(across, down) / min(across, down)
    edge = float(MAX_EDGE)
    for file, part in shown:
        short_side = min(compose.pixels(file, part))
        edge = min(edge, short_side * long_over_short)
    edge = max(edge, MIN_EDGE)
    width, height = _size(style, edge, floor=True)
    return width, height, min(1.0, _upscale(width, height, shown))


def _size(style: Format, long_edge: float, *, floor: bool = False) -> tuple[int, int]:
    across, down = style.shape()
    scale = long_edge / max(across, down) / 2
    rounding = math.floor if floor else round
    return max(1, rounding(across * scale)) * 2, max(1, rounding(down * scale)) * 2


def _inset_matte_versions(over: Sequence[compose.Placed]) -> dict[str, str]:
    return mattes.used_versions(insets.matte_names(on.layer.inset for on in over))


def places_of_shot(
    clip: Clip,
    file: File,
    fps: float,
    playback: Playback,
    span: tuple[int, int],
    stabilising: Stabilising | None,
    filmed: zones.Filmed,
) -> list[float]:
    assert file.video
    footage = clip.out - clip.in_
    chain_span = stabilising.span if stabilising else span
    offset = compose.seek(
        playback.as_filmed,
        span,
        fps,
        footage,
        stabilising,
    )
    seek = max(0.0, begin(clip.in_, file.video) + offset)
    return zones.clip_places(seek, playback, chain_span, fps, filmed.rate)


def _held_within(frames: list[float], joined: list[float]) -> list[float]:
    low, high = min(joined), max(joined)
    return [min(max(each, low), high) for each in frames]


def _frames_read_before(span: tuple[int, int], stabilising: Stabilising | None) -> int:
    return span[0] - stabilising.reading.first if stabilising else 0


def clip_grading(
    folder: Folder,
    clip: Clip,
    file: File,
    cut: Revision,
    fps: float,
    frames: Callable[[zones.Filmed], list[float]],
    label: str = "",
    show_mask: bool = False,
    amounts: list[list[float]] | None = None,
    read_before: int = 0,
) -> compose.Graded:
    cache = folder.state / "cache/grades"
    if amounts and any(amount < 1 for stage in amounts for amount in stage):
        return _partly_graded(
            folder, clip, file, cut, fps, frames, label, amounts, read_before
        )
    if not clip.zones:
        return compose.Graded(
            colour.grade_filter(cache, clip.grade, cut.settings.grade), None
        )
    filmed = zones.Filmed.of(folder, file, clip)
    stages = zones.stages(
        filmed, clip.zones, frames(filmed), fps, show_mask, read_before=read_before
    )
    reel = cut.settings.grade
    after = "" if show_mask else colour.grade_filter(cache, colour.Grade(), reel)
    return compose.Graded(
        colour.grade_filter(cache, clip.grade, colour.Grade()),
        zones.Zoned(stages, after, label),
    )


def _partly_graded(
    folder: Folder,
    clip: Clip,
    file: File,
    cut: Revision,
    fps: float,
    frames: Callable[[zones.Filmed], list[float]],
    label: str,
    amounts: list[list[float]],
    read_before: int,
) -> compose.Graded:
    cache = folder.state / "cache/grades"
    whole = colour.grade_filter(cache, clip.grade, colour.Grade()).removesuffix(",")
    whole_amounts, *zone_amounts = amounts
    kept: list[zones.Stage] = []
    if whole:
        graded = zones.Stage("", whole, None)
        if shown := zones.with_amounts(folder, graded, whole_amounts, fps):
            kept.append(shown)
    if clip.zones:
        filmed = zones.Filmed.of(folder, file, clip)
        kept += zones.stages(
            filmed,
            clip.zones,
            frames(filmed),
            fps,
            shown_by=zone_amounts,
            read_before=read_before,
        )
    reel = colour.grade_filter(cache, colour.Grade(), cut.settings.grade)
    if not kept:
        return compose.Graded(reel, None)
    return compose.Graded("", zones.Zoned(tuple(kept), reel, label))


def _zone_versions(*shown: Clip | Inset) -> dict[str, int | str]:
    used = any(clip.zones for clip in shown)
    return {"zones": zones.ZONES_VERSION} if used else {}


def piece_begins_at(first: int, fps: float, uses: Sequence[effects.Use]) -> int:
    begins_at = round(PIECES_BEGIN_SECONDS * fps)
    if first > begins_at or any(map(effects.needs_reel_time, uses)):
        return first
    return begins_at


def moved_to_piece(
    use: effects.Use, first: int, begins_at: int, fps: float
) -> effects.Use:
    if begins_at == first:
        return use

    def moved(seconds: float) -> float:
        frames_into_the_piece = round(seconds * fps - first, 4)
        return round((begins_at + frames_into_the_piece) / fps, 6)

    return use.model_copy(
        update={
            "from_": moved(use.from_),
            "to": moved(use.to),
            "settings": moved_in_time(use.settings, moved),
        }
    )


def _shows_in(use: effects.Use | collage.Collage, piece: range, fps: float) -> bool:
    covered = effects.frames_between(use.from_, use.to, fps)
    return bool(effects.overlap(covered, piece))


def _is_under_insets(use: effects.Use) -> bool:
    return bool(use.settings.get("under_insets", False))


class Drawn(NamedTuple):
    under_insets: Sequence[str] = ()
    over_all: Sequence[str] = ()
    begins_at: int = 0

    @property
    def every(self) -> list[str]:
        return [*self.under_insets, *self.over_all]


NOTHING_DRAWN = Drawn()


def timed(before: int, chains: Sequence[str]) -> str:
    # After `fps`, a unit of PTS is a frame, so whole numbers are exact. Seconds aren't.
    return f"setpts=PTS+{before},{','.join(chains)},setpts=PTS-STARTPTS"


def _picture(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[int, int],
    fps: float,
    look: Look,
    final: bool,
    playback: Playback,
    span: tuple[int, int],
    gamma: colour.Gamma | None,
    shot_moves: Sequence[moves.Use],
    grading: str,
    zoned: zones.Zoned | None,
    surround: compose.Surround,
    soft: float | list[Key],
    instance: str = "",
    stabilising: Stabilising | None = None,
    plate: compose.Still | None = None,
) -> tuple[str, str]:
    filters, inner = compose.prepare(
        folder,
        file,
        part,
        surround.room(size),
        fps,
        look,
        final,
        playback,
        span,
        gamma,
        shot_moves,
        grading=grading,
        stabilising=stabilising,
        zoned=zoned,
        plate=plate,
    )
    filters += compose.out_of_focus(soft, inner, size[1], fps, span, instance)
    mask = compose.corner_mask(surround, inner, size[1], fps, folder.state)
    return filters, mask


def _filters(
    folder: Folder,
    file: File,
    part: Box,
    size: tuple[int, int],
    fps: float,
    look: Look,
    final: bool,
    playback: Playback,
    span: tuple[int, int],
    gamma: colour.Gamma | None = None,
    before: int = 0,
    drawn: Drawn = NOTHING_DRAWN,
    shot_moves: Sequence[moves.Use] = (),
    grading: str = "",
    scene: compose.Scene | None = None,
    stabilising: Stabilising | None = None,
    surround: compose.Surround = compose.PLAIN,
    zoned: zones.Zoned | None = None,
    soft: float | list[Key] = 0,
    run_up: int = 0,
    into_the_shot: int = 0,
    through_rgb: bool = False,
) -> list[str]:
    drop_run_up = f",trim=start_frame={run_up},setpts=PTS-STARTPTS" if run_up else ""
    filters, mask = _picture(
        folder,
        file,
        part,
        size,
        fps,
        look,
        final,
        playback,
        span,
        gamma,
        shot_moves,
        grading,
        zoned,
        surround,
        soft,
        stabilising=stabilising,
    )
    stop_at_the_last_frame = f",trim=end_frame={span[1]}" if span[1] else ""
    if scene and scene.over:
        to_the_shots_time = f",setpts=PTS+{into_the_shot}" if into_the_shot else ""
        to_the_parts_time = "setpts=PTS-STARTPTS" if into_the_shot else "null"
        begins_at = drawn.begins_at - into_the_shot
        behind = ""
        if drawn.under_insets:
            behind = timed(begins_at, drawn.under_insets) + to_the_shots_time
        shot_first = before - into_the_shot
        stages, label = compose.stack("base", scene, 1, shot_first, under_insets=behind)
        tail = to_the_parts_time
        if drawn.over_all:
            tail = timed(begins_at, drawn.over_all)
        around = compose.fitted(size, surround, label="base_", mask=mask)
        base = (
            f"[0:V:0]{filters}{around}{stop_at_the_last_frame},{RGB}"
            f"{to_the_shots_time}[base]"
        )
        last = f"[{label}]{tail}{drop_run_up},{OUT}[v]"
        graph = ";".join([base, *stages, last])
        return ["-map", "[v]", "-an", "-filter_complex", graph]
    if drawn.every or through_rgb:
        around = compose.fitted(size, surround, mask=mask)
        chains = f",{timed(drawn.begins_at, drawn.every)}" if drawn.every else ""
        filters += f"{around}{stop_at_the_last_frame},{RGB}{chains}{drop_run_up},{OUT}"
    else:
        filters += compose.converted_and_fitted(size, surround, mask)
        filters += stop_at_the_last_frame
        filters += drop_run_up
    return ["-map", "0:V:0", "-an", "-vf", filters]


# One argument can be 128 KiB at most on Linux. A chain of keyed speed grows with the shot,
# and a push on a curve ease is longer than that whatever the shot.
LONGEST_INLINE_FILTERS = 60_000
OPTIONS_TO_READ_FILTERS_FROM_A_FILE = {
    "-vf": ("-/filter:v", "-filter_script:v"),
    "-filter_complex": ("-/filter_complex", "-filter_complex_script"),
}


def with_long_filters_in_files(folder: Folder, options: list[str]) -> list[str]:
    given = list(options)
    for at, (option, filters) in enumerate(pairwise(options)):
        spellings = OPTIONS_TO_READ_FILTERS_FROM_A_FILE.get(option)
        if spellings and len(filters) > LONGEST_INLINE_FILTERS:
            newer, older = spellings
            read_as = newer if ffmpeg_reads_options_from_files() else older
            given[at : at + 2] = read_as, str(_filters_file(folder, filters))
    return given


def _filters_file(folder: Folder, filters: str) -> Path:
    script = folder.state / "cache/filters" / f"{fingerprint(filters)[3:27]}.txt"
    if not script.exists():
        write_atomically(script, lambda file: file.write(filters.encode()))
    return script


def instance_names(uses: list[effects.Use]) -> list[str]:
    seen: Counter[str] = Counter()
    names = []
    for use in uses:
        digest = hashlib.sha1(
            json.dumps(use.model_dump(by_alias=True), sort_keys=True).encode()
        ).hexdigest()[:8]
        names.append(f"effect{digest}{seen[digest]}")
        seen[digest] += 1
    return names


class _ShowingCollage(NamedTuple):
    shown: collage.Collage
    whole: effects.Canvas
    places: list[tuple[int, effects.Canvas]]


class _NeedsTheShot(Exception): ...


def _refuse_the_shot(*_: object) -> NoReturn:
    raise _NeedsTheShot


# Cut-outs are made one by one in the order of the reel, so a layer that needs one is left
# to the shot's own thread.
def _without_the_shot(canvas: effects.Canvas) -> effects.Canvas:
    return canvas._replace(
        matte_of=None,
        objects=_refuse_the_shot,
        scenery=_refuse_the_shot,
        plate_of=_refuse_the_shot,
    )


@dataclass
class Shoot:
    folder: Folder
    cut: Revision
    name: str
    style: Format
    size: tuple[int, int]
    mode: Mode
    final: bool
    cache: Path
    files: dict[str, File]
    bitrate: float
    uses: list[effects.Use]
    layers: list[compose.Layer]
    readings: list[Reading]
    layer_turns: BoundedSemaphore = field(
        default_factory=lambda: BoundedSemaphore(processors_of_this_machine())
    )

    def looks_back(self, frame: int) -> bool:
        return any(
            effects.find(use.effect).extra.get("reads_earlier_frames")
            and frame in effects.frames_between(use.from_, use.to, self.style.fps)
            for use in self.uses
        )

    def _stabilising_of(self, number: int) -> Stabilising | None:
        clip = self.cut.clips[number]
        if clip.steady is None:
            return None
        return _stabilising(
            self.folder,
            self.final,
            self.files[clip.file],
            clip,
            self.readings[number],
            self.style.fps,
            partial(self._size_to_steady, clip),
        )

    def _size_to_steady(self, clip: Clip, whole: tuple[int, int]) -> tuple[int, int]:
        file, fps = self.files[clip.file], self.style.fps
        if self._playback(clip, file).follow:
            return whole
        part = self._part(clip, file)
        inner = compose.inner_size(file, part, self._surround(clip).room(self.size))
        crop = compose.pixels(file, part)
        return compose.size_to_steady(whole, crop, inner, clip.moves, fps)

    def _scene(self, over: Sequence[compose.Placed]) -> compose.Scene:
        return compose.Scene(
            self.folder,
            self.name,
            self.size,
            self.style.fps,
            self.cut.settings.look,
            self.final,
            self.cut.settings.grade,
            self.mode,
            self.cut.settings.framing,
            over,
            self._painted,
            self._measured,
            self.layers,
            self._zoned_inset,
        )

    def _zoned_inset(self, on: compose.Placed, label: str) -> compose.Graded:
        layer = on.layer
        clip, fps = clip_of_inset(layer.inset), self.style.fps
        span = (on.first - layer.first, on.stop - on.first)
        return clip_grading(
            self.folder,
            clip,
            layer.file,
            self.cut,
            fps,
            partial(
                places_of_shot,
                clip,
                layer.file,
                fps,
                layer.playback,
                span,
                layer.stabilising,
            ),
            label,
            read_before=_frames_read_before(span, layer.stabilising),
        )

    def _measured(self, on: compose.Placed) -> None:
        fed = compose.fed(on, self.style.fps)
        if fed.stabilising:
            path, start, _ = _source_of(self.folder, fed, self.final).played
            _measure(self.folder, fed.stabilising, path, start)

    def _painted(
        self, layer: compose.Layer, filters: str, size: tuple[int, int]
    ) -> Path:
        inset, file, fps = layer.inset, layer.file, self.style.fps
        assert inset.paint
        source = _source_of(
            self.folder, compose.Fed(inset.in_, file, 0.0, 1), self.final
        )
        still = (
            self.cache / f"still-{short_fingerprint([source.name, filters], 24)}.png"
        )
        if not still.exists():
            refuse_links(still)
            still.parent.mkdir(parents=True, exist_ok=True)
            _play(
                self.folder,
                partial(run_tool, "ffmpeg", output=still, folder=self.folder.state),
                [source.played],
                [
                    *("-map", "0:V:0", "-an", "-vf", filters),
                    *("-frames:v", "1", "-pix_fmt", "rgb24"),
                ],
            )
        frames = frame_at(inset.to, fps) - frame_at(inset.from_, fps)
        return paint.layer(still, inset.paint, size, frames, fps, self.cache)

    def _amounts(self, number: int, span: tuple[int, int]) -> list[list[float]] | None:
        clip, starts = reel_starts(self.cut.clips)[number]
        return making_of.amounts(
            clip.making_of,
            len(clip.zones),
            starts,
            clip.length,
            self.style.fps,
            span,
            clip.reverse,
        )

    def _object_in_shot(
        self, use: effects.Use, around: PointedObject | ZoneOutline
    ) -> effects.ObjectInShot:
        fps = self.style.fps
        unfollowed = "the line doesn't follow"
        shot = shot_shown_at(self.folder, self.cut, use.from_, fps)
        refuse_unfollowed(shot, unfollowed)
        refuse_past_shot(shot, use.from_, use.to, fps)
        part = self._visible_part(shot, unfollowed)
        surround = self._surround(shot.clip)
        if isinstance(around, ZoneOutline):
            return zone_in_shot(
                self.folder, shot, around.zone, part, self.size, surround, fps
            )
        return object_in_shot(self.folder, shot, around, part, self.size, surround, fps)

    def _visible_part(self, shot: Shot, unfollowed: str) -> Box:
        path = self._playback(shot.clip, shot.file).follow
        return visible_part(shot, self.name, self.size, self.mode, path, unfollowed)

    def _scenery(
        self, use: effects.Use, patch: effects.Patch | None
    ) -> effects.Scenery:
        fps = self.style.fps
        unfollowed = "the magpie doesn't follow"
        shot = shot_shown_at(self.folder, self.cut, use.from_, fps, clip_video)
        refuse_unfollowed(shot, unfollowed)
        refuse_past_shot(
            shot,
            use.from_,
            use.to,
            fps,
            "the magpie stays on one shot",
            "or set its follow to none",
        )
        return scenery_in_shot(
            self.folder,
            shot,
            patch,
            self._visible_part(shot, unfollowed),
            self.size,
            self._surround(shot.clip),
            use.from_,
            fps,
        )

    def _drawn(
        self,
        first: int,
        frames: int,
        matte_of: Callable[[SoftObject], str] | None = None,
        plate_of: Callable[..., str] | None = None,
        whole_shot: range | None = None,
    ) -> tuple[Drawn, dict[str, int | str]]:
        width, height = self.size
        fps = self.style.fps
        piece = range(first, first + frames)
        uses = [use for use in self.uses if _shows_in(use, piece, fps)]
        showing = self._collages_showing(first, frames)
        if whole_shot is None:
            whole_shot_from = None
            begins_at = self._begins_at(piece, bool(showing))
        else:
            has_collage = any(
                _shows_in(each, whole_shot, fps) for each in self.cut.collages
            )
            whole_shot_from = self._begins_at(whole_shot, has_collage)
            begins_at = whole_shot_from + first - whole_shot.start
        canvases = []
        for number, use in enumerate(uses):
            moved = moved_to_piece(use, first, begins_at, fps)
            canvas = effects.Canvas(
                width,
                height,
                fps,
                moved.from_,
                moved.to,
                self.cache,
                begins_at,
                frames,
                f"effect{number}",
                matte_of,
                partial(self._object_in_shot, use),
                partial(self._scenery, use),
                plate_of and partial(plate_of, f"effect{number}"),
                whole_shot_from,
            )
            canvases.append((moved, canvas))
        self._make_layers_ahead(showing, canvases)
        gathered = self._laid_collages(showing, matte_of)
        under_insets, over_all = (
            [
                effects.filters(use, canvas)
                for use, canvas in canvases
                if _is_under_insets(use) == under
            ]
            for under in (True, False)
        )
        versions: dict[str, int | str] = {
            use.effect: effects.find(use.effect).version for use in uses
        }
        if gathered:
            versions["collage"] = collage.VERSION
        drawn = Drawn(under_insets, [*gathered, *over_all], begins_at)
        return drawn, versions | effects.matte_versions(uses)

    def _begins_at(self, shown: range, has_collage: bool) -> int:
        # A part counts its time as the whole shot would, or keys and expressions round
        # differently and an edge can land a pixel away.
        if has_collage:
            return shown.start
        fps = self.style.fps
        return piece_begins_at(
            shown.start, fps, [use for use in self.uses if _shows_in(use, shown, fps)]
        )

    def _goes_through_rgb(self, shot: range) -> bool:
        fps = self.style.fps
        return (
            bool(compose.placed(self.layers, shot.start, len(shot)))
            or any(_shows_in(use, shot, fps) for use in self.uses)
            or bool(self._collages_showing(shot.start, len(shot)))
        )

    def _collages_showing(self, first: int, frames: int) -> list[_ShowingCollage]:
        showing = []
        for each in self.cut.collages:
            whole = effects.Canvas(
                *self.size,
                self.style.fps,
                each.from_,
                each.to,
                self.cache,
                first,
                frames,
                "collage",
            )
            if not effects.touches(whole):
                continue
            places = [
                (place, on)
                for place, cell in enumerate(each.cells)
                if effects.touches(
                    on := whole._replace(start=cell.lands, end=collage.ends(each, cell))
                )
            ]
            if places or each.background:
                showing.append(_ShowingCollage(each, whole, places))
        return showing

    def _laid_collages(
        self,
        showing: Sequence[_ShowingCollage],
        matte_of: Callable[[SoftObject], str] | None,
    ) -> list[str]:
        chains = []
        for number, (each, unnumbered, places) in enumerate(showing):
            label = f"collage{number}"
            whole = unnumbered._replace(instance=label)
            cells = [
                self._laid_cell(
                    on._replace(instance=f"{label}cell{number}"), each, place
                )
                for number, (place, on) in enumerate(places)
            ]
            laid: list[str] = []
            if each.background:
                background = collage.background_chain(
                    whole, each.background, cells_follow=bool(cells)
                )
                laid.append(background)
            laid += cells
            laid += self._opening(each, whole)
            if each.behind:
                on = whole._replace(instance=f"{label}behind", matte_of=matte_of)
                laid = [effects.behind_the_object(on, ",".join(laid), each.behind)]
            chains += laid
        return chains

    def room_in_collages(self) -> list[str]:
        fps = self.style.fps
        warnings = []
        for number, each in enumerate(self.cut.collages, 1):
            if each.behind:
                frames = effects.frames_between(each.from_, each.to, fps)
                mattes = self._small_mattes(each.behind, frames)
                looked_at = frames[::FRAMES_PER_LOOK]
                label = f"Collage {number} in {self.name}"
                warnings += room_warnings(label, each, mattes, looked_at, fps)
        return warnings

    def _small_mattes(self, thing: SoftObject, frames: range) -> NDArray[np.uint8]:
        fps = self.style.fps
        number = shot_number_at(self.cut, frames.start / fps, fps) - 1
        clip = self.cut.clips[number]
        starts = frame_at(reel_starts(self.cut.clips)[number][1], fps)
        playback, _ = self._playback_and_between(number)
        span = (frames.start - starts, len(frames))
        chain = self._object_matte(
            clip,
            self.files[clip.file],
            playback,
            span,
            self._stabilising_of(number),
            thing,
        )
        width, height = (
            max(1, round(edge * LOOK_LONG_EDGE / max(self.size))) for edge in self.size
        )
        looks = f"select='not(mod(n,{FRAMES_PER_LOOK}))',scale={width}:{height}"
        raw = run_tool(
            "ffmpeg",
            *("-filter_complex", f"{chain},{looks},format=gray[matte]"),
            *("-map", "[matte]", "-fps_mode", "passthrough"),
            *("-frames:v", str(len(frames[::FRAMES_PER_LOOK]))),
            *("-pix_fmt", "gray", "-f", "rawvideo"),
            timeout=60 + 10 * len(frames),
        )
        return np.frombuffer(raw, np.uint8).reshape(-1, height, width)

    def _make_layers_ahead(
        self,
        showing: Sequence[_ShowingCollage],
        canvases: Sequence[tuple[effects.Use, effects.Canvas]],
    ) -> None:
        layers: list[Callable[[], object]] = [
            partial(effects.filters, use, _without_the_shot(canvas))
            for use, canvas in canvases
        ]
        layers += [
            partial(self.cell, each, each.cells[place])
            if each.cells[place].object
            else partial(self._laid_cell, on, each, place)
            for each, _, places in showing
            for place, on in places
        ]

        failed = Event()

        def make(layer: Callable[[], object]) -> None:
            with self.layer_turns, ending_with_the_first_failure(failed):
                if not failed.is_set():
                    with suppress(_NeedsTheShot):
                        layer()

        threads = processors_of_this_machine() if budget_in_use.get() else 1
        tools.run_at_once([partial(make, each) for each in layers], threads)

    def _laid_cell(self, on: effects.Canvas, shown: collage.Collage, place: int) -> str:
        cell, fps = shown.cells[place], self.style.fps
        box = collage.cell_pixels(shown, cell, self.size)
        movie = self.cell(shown, cell)
        is_picture = collage.is_one_picture(shown, cell, fps)
        if not collage.is_scaled(shown) and not cell.turn:
            drawn = collage.drawn_on_cell(on, shown, place, 1)
            edge = self._cell_edge(on, shown, place, (box.width, box.height), 1)
            return collage.cell_chain(
                on, movie, box, on.instance, drawn, edge, is_picture
            )
        made = collage.made_pixels(shown, cell, self.size, fps)
        largest = collage.largest_scale(shown, cell, fps)
        drawn = collage.drawn_on_cell(on, shown, place, largest)
        size = made.width, made.height
        edge = self._cell_edge(on, shown, place, size, largest)
        scale = collage.scale_of(shown, cell)
        return collage.moving_chain(
            on,
            movie,
            box,
            size,
            scale,
            shown.around,
            on.instance,
            drawn,
            edge,
            cell.turn,
            is_picture,
        )

    def _cell_edge(
        self,
        on: effects.Canvas,
        shown: collage.Collage,
        place: int,
        size: tuple[int, int],
        grown: float,
    ) -> str:
        cell = shown.cells[place]
        seen = None
        if cell.object:
            clip = clip_of_cell(cell, collage.ends(shown, cell))
            shot = shot_of(self.folder, place + 1, clip, cell.lands, "Cell")._replace(
                holds_its_pictures=True
            )
            encoded = compose.even_up(size[0]), compose.even_up(size[1])
            part = self._cell_part(cell, encoded)
            seen = object_in_shot(
                self.folder, shot, cell.object, part, encoded, compose.PLAIN, on.fps
            )
        return cell_edge(on, cell, size, grown, seen)

    def _opening(self, shown: collage.Collage, whole: effects.Canvas) -> list[str]:
        if not shown.opens:
            return []
        fps = self.style.fps
        frames = collage.opening_frames(shown, fps)
        on = whole._replace(start=frames.start / fps, instance=f"{whole.instance}opens")
        if not effects.touches(on):
            return []
        cell = shown.cells[shown.opens.cell - 1]
        made, grown = self.opened(shown, cell)
        rest = frames.start - 1
        return [collage.grown_chain(on, made, grown, rest, on.instance)]

    def cell(self, shown: collage.Collage, cell: collage.Cell) -> Path:
        file = self.files[cell.file]
        fps = self.style.fps
        box = collage.made_pixels(shown, cell, self.size, fps)
        size = collage.even_size(box)
        part = self._cell_part(cell, size)
        from_original = self._cell_reads_original(file, part, box)
        is_picture = collage.is_one_picture(shown, cell, fps)
        frames = frame_at(collage.ends(shown, cell), fps) - frame_at(cell.lands, fps)
        span = (0, 1 if is_picture else frames)
        make = partial(_make_cell, ".mkv" if is_picture else ".mp4")
        return self._cell_segment(
            cell, part, size, size, span, from_original, is_picture, make
        )

    def opened(
        self, shown: collage.Collage, cell: collage.Cell
    ) -> tuple[Path, collage.Grown]:
        file = self.files[cell.file]
        assert file.video
        fps = self.style.fps
        box = collage.cell_pixels(shown, cell, self.size)
        padded = collage.even_size(box)
        part = self._cell_part(cell, padded)
        cell_source = compose.source_size(
            self.folder, file, self._cell_reads_original(file, part, box)
        )
        box_seen = collage.seen_in(
            collage.taken_by_crop(part, cell_source),
            compose.inner_size(file, part, padded),
            padded,
            (box.width, box.height),
        )
        width, height = self.size
        subject, crop = self._framing_after(shown, cell)
        shot_part = view(file.video, width / height, subject, crop, "fill")
        source = compose.source_size(
            self.folder, file, reads_original(file, self.final)
        )
        frame_seen = collage.seen_in(
            collage.taken_by_crop(shot_part, source),
            compose.inner_size(file, shot_part, self.size),
            self.size,
            self.size,
        )
        around = collage.around_both(box_seen, frame_seen, source)
        wanted = (
            round(around[2] / frame_seen[2] * width / 2) * 2,
            round(around[3] / frame_seen[3] * height / 2) * 2,
        )
        frames = collage.opening_frames(shown, fps)
        span = (frames.start - frame_at(cell.lands, fps), len(frames))
        inner = compose.inner_size(file, around, wanted)
        made_size = inner[0], inner[1]
        original = reads_original(file, self.final)
        made = self._cell_segment(cell, around, wanted, made_size, span, original)
        return made, collage.Grown(box, box_seen, frame_seen, around, made_size)

    def _framing_after(
        self, shown: collage.Collage, cell: collage.Cell
    ) -> tuple[Box | None, Crop | None]:
        fps = self.style.fps
        end = frame_at(shown.to, fps)
        for clip, start in reel_starts(self.cut.clips):
            running = frame_at(start, fps) <= end < frame_at(start + clip.length, fps)
            crop = clip.crops.get(self.name)
            if running and clip.file == cell.file and not fits_whole(crop, self.mode):
                return clip.subject, crop
        return cell.subject, cell.crops.get(self.name)

    def _cell_part(self, cell: collage.Cell, size: tuple[int, int]) -> Box:
        video = self.files[cell.file].video
        assert video
        crop = cell.crops.get(self.name)
        return view(video, size[0] / size[1], cell.subject, crop, "fill")

    def _cell_reads_original(self, file: File, part: Box, box: collage.Pixels) -> bool:
        return self.final and not collage.from_proxy(
            compose.pixels(file, part), self._proxy(file), box
        )

    def _cell_segment(
        self,
        cell: collage.Cell,
        part: Box,
        room: tuple[int, int],
        made_size: tuple[int, int],
        span: tuple[int, int],
        from_original: bool,
        is_picture: bool = False,
        make: SegmentMaker | None = None,
    ) -> Path:
        file = self.files[cell.file]
        fps = self.style.fps
        mean = flicker.mean_of_pictures(
            self.folder, file, cell.in_, cell.out, from_original
        )
        playback = Playback(cell.speed, freeze=cell.freeze, mean=mean)
        grading = colour.grade_filter(
            self.folder.state / "cache/grades", colour.Grade(), self.cut.settings.grade
        )
        framing = self.cut.settings.framing
        surround = compose.box_surround(cell.crops.get(self.name), "fill", framing)
        filters, _ = compose.prepare(
            self.folder,
            file,
            part,
            room,
            fps,
            self.cut.settings.look,
            from_original,
            playback,
            span,
            cell.gamma,
            grading=grading,
        )
        frames = span[1]
        area = made_size[0] * made_size[1] / (self.size[0] * self.size[1])
        encoding = (
            [*LOSSLESS, "-pix_fmt", "yuv420p", "-threads", str(PROCESSORS_A_CELL)]
            if is_picture
            else self._encode(max(1.0, area))
        )
        options = [
            *("-map", "0:V:0", "-an"),
            *("-vf", filters + compose.converted_and_fitted(made_size, surround)),
            *encoding,
            *("-frames:v", str(frames)),
        ]
        later = compose.seek(playback, span, fps, cell.out - cell.in_)
        fed = [compose.Fed(cell.in_, file, later, cell.speed)]
        timeout = 60 + 60 * frames / fps
        versions = {"collage": collage.VERSION}
        return _make_fed_segment(
            self.folder, fed, options, versions, from_original, timeout, make
        )

    def _proxy(self, file: File) -> collage.Proxy:
        assert file.video
        wide, high = proxy_size(self.folder, file)
        return collage.Proxy(
            wide / file.video.width,
            high / file.video.height,
            keeps_every_frame(self.folder, file),
            colour.is_hdr(self.folder, file),
        )

    def _encode(self, times_the_frame: float = 1) -> list[str]:
        # Without B-frames, so that joined segments keep even times.
        keyframes = _frames_between_keyframes(self.style.fps)
        bitrate = self.bitrate * times_the_frame
        return [*h264(bitrate, keyframe_every=keyframes), "-bf", "0"]

    def _part(self, clip: Clip, file: File) -> Box:
        assert file.video
        width, height = self.size
        crop = clip.crops.get(self.name)
        return view(file.video, width / height, clip.subject, crop, self.mode)

    def _surround(self, clip: Clip) -> compose.Surround:
        crop = clip.crops.get(self.name)
        return compose.surround_for(crop, self.mode, self.cut.settings.framing)

    def _playback(self, clip: Clip, file: File) -> Playback:
        width, height = self.size
        path = followed(
            clip, file, width / height, clip.crops.get(self.name), self.mode, self.cut
        )
        mean = _mean_of_pictures(self.folder, file, clip, self.final)
        return _making(clip, file, self.style.fps)._replace(follow=path, mean=mean)

    def _playback_and_between(
        self, number: int
    ) -> tuple[Playback, timing.PicturesBetween | None]:
        clip, fps = self.cut.clips[number], self.style.fps
        file, reading = self.files[clip.file], self.readings[number]
        playback = self._playback(clip, file)
        if self.final or clip.steady or not playback.making_run_up:
            return playback, None
        return _pictures_made_once(
            self.folder,
            file,
            clip.in_,
            clip.speed,
            playback,
            reading,
            clip.out - clip.in_,
            fps,
        )

    def _object_matte(
        self,
        clip: Clip,
        file: File,
        playback: Playback,
        span: tuple[int, int],
        stabilising: Stabilising | None,
        thing: SoftObject,
        *,
        of_the_footage_shown: bool = False,
    ) -> str:
        moving_video(file)
        fps = self.style.fps
        filmed = zones.Filmed.of(self.folder, file, clip)
        frames_of = partial(
            places_of_shot,
            clip,
            file,
            fps,
            span=span,
            stabilising=stabilising,
            filmed=filmed,
        )
        shown = frames_of(playback=playback)
        if of_the_footage_shown and not clip.freeze:
            whole = frames_of(playback=playback.as_filmed)
            if stabilising:
                # The trace counts frames from the start of the whole reading, so
                # frames outside the join are still drawn, from its nearest ones.
                skipped = span[0] - stabilising.reading.first
                joined = slice(skipped, skipped + span[1])
                shown = _held_within(shown, shown[joined] or shown)
                whole = _held_within(whole, whole[joined] or whole)
            filmed = filmed._replace(
                in_=min(whole) / filmed.rate, out=(max(whole) + 1) / filmed.rate
            )
        surround = self._surround(clip)
        bars_too = thing.reaches_blurred_bars and surround.behind == "blur"
        placed_as = compose.geometry(
            self.folder,
            file,
            self._part(clip, file),
            surround.room(self.size),
            fps,
            self.final,
            playback,
            span,
            clip.moves,
            stabilising,
        )
        corners = ""
        if bars_too:
            corners = compose.corner_mask(
                surround, placed_as.inner, self.size[1], fps, self.folder.state
            )
        return compose.mask_over_shot(
            zones.window_video(filmed, None, thing, shown, fps),
            placed_as,
            self.size,
            fps,
            span[1],
            playback.reverse,
            bars_too,
            corners,
        )

    def _plate(
        self,
        number: int,
        clip: Clip,
        file: File,
        playback: Playback,
        span: tuple[int, int],
        instance: str,
        thing: SoftObject,
        empty: effects.Stretch | None,
        shown: range,
    ) -> str:
        moving_video(file)
        stabilising = self._stabilising_of(number)
        if stabilising and not stabilising.held:
            raise UserError(
                "erase can't be used on a shot whose steady only smooths the camera, "
                "because it needs one that stands still. Fix: give the shot steady "
                '{"hold": seconds of the clip}, or take erase out'
            )
        fps, size = self.style.fps, self.size
        filmed = zones.Filmed.of(self.folder, file, clip)
        played = places_of_shot(clip, file, fps, playback, span, stabilising, filmed)
        in_reel_order = played[::-1] if playback.reverse else played
        assert file.video
        turned = reads_original(file, self.final) and file.video.rotation % 180 != 0
        source = footage_of(self.folder, file, self.final)
        last = len(in_reel_order) - 1
        places = [in_reel_order[min(slot, last)] for slot in shown]
        needed = {whole(place) for place in places for whole in (math.floor, math.ceil)}
        held = None
        if stabilising and stabilising.held:
            held = plates.HeldView(
                stabilising.held.start,
                stabilising.held.enlarge,
                partial(
                    _held_picture,
                    self.folder,
                    stabilising,
                    stabilising.held,
                    source.path,
                ),
            )
        plate = plates.clean_plate(filmed, thing, empty, needed, source, fps, held)
        every_pixel_has_its_colour = held and reads_original(file, self.final)
        chroma_step = (
            (1, 1)
            if every_pixel_has_its_colour
            else plates.chroma_step(source.path, turned)
        )
        without = clip.model_copy(
            update={"zones": zones.with_object_gone(clip.zones, thing)}
        )
        graded = clip_grading(
            self.folder,
            without,
            file,
            self.cut,
            fps,
            lambda _: played,
            instance,
            amounts=self._amounts(number, span),
            read_before=_frames_read_before(span, stabilising),
        )
        surround = self._surround(clip)
        chain, corners = _picture(
            self.folder,
            file,
            self._part(clip, file),
            size,
            fps,
            self.cut.settings.look,
            self.final,
            playback,
            span,
            clip.gamma,
            clip.moves,
            graded.grading,
            graded.zoned,
            surround,
            clip.soft,
            instance,
            stabilising,
            plate=compose.Still(plate, chroma_step),
        )
        around = compose.fitted(size, surround, label=f"{instance}_", mask=corners)
        return f"{chain}{around},{RGB},trim=end_frame={span[1]}"

    def _object_video(
        self,
        number: int,
        shot: WindowShot,
        frames: int,
        pointed: PointedObject,
    ) -> Path:
        file = self.files[shot.clip.file]
        playback, _ = self._playback_and_between(number)
        span = (shot.offset, frames)
        try:
            chain = self._object_matte(
                shot.clip,
                file,
                playback,
                span,
                shot.stabilising,
                SoftObject.model_validate({**pointed.model_dump(), "soft": 0}),
                of_the_footage_shown=True,
            )
        except UserError as refusal:
            raise type(refusal)(
                f"{refusal}. For through, object.at is a point on the object at that "
                "--start"
            ) from refusal
        made = short_fingerprint([chain, frames], 24)
        output = self.cache / "mattes" / f"object-{made}.mkv"
        if output.exists():
            return output
        refuse_links(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        if shot.stabilising:
            footage = shot.clip.out - shot.clip.in_
            seek = compose.seek(
                playback, span, self.style.fps, footage, shot.stabilising
            )
            fed = compose.Fed(
                shot.clip.in_, file, seek, shot.clip.speed, shot.stabilising
            )
            path, start, _ = _source_of(self.folder, fed, self.final).played
            _measure(self.folder, shot.stabilising, path, start)
        run_tool(
            "ffmpeg",
            *("-filter_complex", f"{chain}[matte]", "-map", "[matte]"),
            *("-c:v", "ffv1", "-frames:v", str(frames)),
            output=output,
            folder=output.parent,
            timeout=60 + 10 * frames,
        )
        return output

    def shot(
        self,
        number: int,
        first: int,
        frames: int,
        skip: int,
        run_up: int = 0,
        whole_shot: range | None = None,
        after_a_join: bool = False,
        make: SegmentMaker | None = None,
    ) -> Path:
        shown = frames
        first, frames, skip = first - run_up, frames + run_up, skip - run_up
        clip = self.cut.clips[number]
        file = self.files[clip.file]
        stabilising = self._stabilising_of(number)
        playback, between = self._playback_and_between(number)
        matte_of = partial(
            self._object_matte, clip, file, playback, (skip, frames), stabilising
        )
        plate_of = partial(self._plate, number, clip, file, playback, (skip, frames))
        drawn, versions = self._drawn(first, frames, matte_of, plate_of, whole_shot)
        over = compose.placed(self.layers, first, frames)
        versions |= _inset_matte_versions(over) | _zone_versions(
            clip, *(on.layer.inset for on in over)
        )
        graded = clip_grading(
            self.folder,
            clip,
            file,
            self.cut,
            self.style.fps,
            partial(
                places_of_shot,
                clip,
                file,
                self.style.fps,
                playback,
                (skip, frames),
                stabilising,
            ),
            amounts=self._amounts(number, (skip, frames)),
            read_before=_frames_read_before((skip, frames), stabilising),
        )
        options = [
            *_filters(
                self.folder,
                file,
                self._part(clip, file),
                self.size,
                self.style.fps,
                self.cut.settings.look,
                self.final,
                playback,
                (skip, frames),
                clip.gamma,
                first,
                drawn,
                clip.moves,
                grading=graded.grading,
                zoned=graded.zoned,
                scene=self._scene(over),
                stabilising=stabilising,
                surround=self._surround(clip),
                soft=clip.soft,
                run_up=run_up,
                into_the_shot=first - whole_shot.start if whole_shot else 0,
                through_rgb=whole_shot is not None
                and self._goes_through_rgb(whole_shot),
            ),
            *self._encode(),
            *(without_a_sharp_start(self.bitrate) if after_a_join else []),
            *("-frames:v", str(shown)),
        ]
        later = compose.seek(
            playback,
            (skip, frames),
            self.style.fps,
            clip.out - clip.in_,
            stabilising,
        )
        return _segment(
            self.folder,
            clip,
            file,
            options,
            versions,
            self.final,
            later,
            [compose.fed(each, self.style.fps) for each in over],
            stabilising,
            make,
            between,
        )

    def window(
        self,
        number: int,
        joined: Joined,
        first: int,
        shot_frames: int,
        shots_up_to_here: tuple[transitions.Finished, ...],
        make: SegmentMaker | None = None,
    ) -> Path:
        clip, after = self.cut.clips[number], self.cut.clips[number + 1]
        name, frames = clip.then.transition, joined.frames
        overlap = transitions.needs_overlap(name)
        fps, (width, height) = self.style.fps, self.size
        frame_count = f"setpts=N/({fps}*TB)"
        hold_a = (
            f",trim=end_frame={joined.before},{frame_count}"
            f",tpad=stop={joined.after}:stop_mode=clone"
        )
        hold_b = (
            f",trim=end_frame={joined.after},{frame_count}"
            f",tpad=start={joined.before}:start_mode=clone,{frame_count}"
        )
        shots = [
            WindowShot(
                clip,
                shot_frames - joined.before,
                joined.frames if overlap else joined.before,
                "a",
                "" if overlap else hold_a,
                self._stabilising_of(number),
            ),
            WindowShot(
                after,
                -joined.before if overlap else 0,
                joined.frames if overlap else joined.after,
                "b",
                "" if overlap else hold_b,
                self._stabilising_of(number + 1),
            ),
        ]
        over = compose.placed(self.layers, first, frames)
        carried = [
            [on for on in over if on.layer.shot == each]
            for each in (number, number + 1)
        ]
        on_top = [on for on in over if on.layer.shot is None]
        over = [*carried[0], *carried[1], *on_top]
        insets_before = 0
        chains: list[str] = []
        sources: list[compose.Fed] = []
        pictures_without_insets: list[str] = []
        for input_number, (each, offset, played, label, hold, stabilising) in enumerate(
            shots
        ):
            file = self.files[each.file]
            assert file.video
            span = (offset, played if each.reverse else joined.frames)
            playback, between = self._playback_and_between(number + input_number)
            seek = compose.seek(playback, span, fps, each.out - each.in_, stabilising)
            sources.append(
                compose.Fed(each.in_, file, seek, each.speed, stabilising, between)
            )
            graded = clip_grading(
                self.folder,
                each,
                file,
                self.cut,
                fps,
                partial(places_of_shot, each, file, fps, playback, span, stabilising),
                label,
                amounts=self._amounts(number + input_number, span),
                read_before=_frames_read_before(span, stabilising),
            )
            surround = self._surround(each)
            head, inner = compose.prepare(
                self.folder,
                file,
                self._part(each, file),
                surround.room(self.size),
                fps,
                self.cut.settings.look,
                self.final,
                playback,
                span,
                each.gamma,
                each.moves,
                grading=graded.grading,
                stabilising=stabilising,
                zoned=graded.zoned,
            )
            head += compose.out_of_focus(each.soft, inner, height, fps, span, label)
            fill = compose.fitted(
                self.size,
                surround,
                label=f"shot{input_number}_",
                mask=compose.corner_mask(
                    surround, inner, height, fps, self.folder.state
                ),
            )
            without_insets = f"{head}{fill},{RGB},setsar=1{hold}"
            pictures_without_insets.append(without_insets)
            picture = f"[{input_number}:V:0]{without_insets}"
            on_shot = carried[input_number]
            if on_shot:
                laid, stacked = compose.stack(
                    f"{label}_alone",
                    self._scene(on_shot),
                    len(shots) + insets_before,
                    first,
                    insets_before,
                )
                chains += [f"{picture}[{label}_alone]", *laid]
                picture = f"[{stacked}]fps={fps}:start_time=0"
                insets_before += len(on_shot)
            chains.append(f"{picture}[{label}]")
        drawn, versions = self._drawn(first, frames)

        def object_video(side: transitions.Side, pointed: PointedObject) -> Path:
            index = "ab".index(side)
            return self._object_video(number + index, shots[index], frames, pointed)

        def grey_first_frame(side: transitions.Side) -> Path:
            index = "ab".index(side)
            graph = f"[0:V:0]{pictures_without_insets[index]},format=gray[v]"
            options = [
                *("-filter_complex", graph, "-map", "[v]", "-an"),
                *("-c:v", "ffv1", "-frames:v", "1"),
            ]
            return _make_fed_segment(
                self.folder,
                [sources[index]],
                options,
                used_versions([clip, after]) | _zone_versions(clip, after),
                self.final,
                60 + 10 * frames,
                _make_grey_still,
            )

        on = transitions.Window(
            width,
            height,
            fps,
            frames,
            self.cache,
            shots_up_to_here=shots_up_to_here,
            objects=object_video,
            grey_first_frame=grey_first_frame,
        )
        graph = transitions.graph(clip.then, on)
        versions |= _inset_matte_versions(over)
        stages, label = compose.stack(
            "window",
            self._scene(on_top),
            len(shots) + insets_before,
            first,
            insets_before,
            timed(drawn.begins_at, drawn.under_insets) if drawn.under_insets else "",
        )
        sources += [compose.fed(each, fps) for each in over]
        inset_chains = stages[: len(on_top)]
        overlays = stages[len(on_top) :]
        tail = ""
        if drawn.over_all:
            tail = f",{timed(drawn.begins_at, drawn.over_all)}"
        if on_top or drawn.under_insets:
            last = [
                f"{graph},fps={fps}:start_time=0[window]",
                *overlays,
                f"[{label}]null{tail},{OUT}[v]",
            ]
        else:
            last = [f"{graph},fps={fps}:start_time=0{tail},{OUT}[v]"]
        whole_graph = ";".join([*chains, *inset_chains, *last])
        options = [
            *("-filter_complex", whole_graph),
            *("-map", "[v]", "-an"),
            *self._encode(),
            *("-frames:v", str(frames)),
        ]
        return _make_fed_segment(
            self.folder,
            sources,
            options,
            versions
            | used_versions([clip])
            | _zone_versions(clip, after, *(on.layer.inset for on in over)),
            self.final,
            60 + 10 * frames,
            make,
        )


def _dip_out(last: Clip, frames: int, total: int, fps: float) -> list[effects.Use]:
    then = last.then
    if then.transition != "dip" or then.length is None:
        return []
    covered = min(window_frames(then.length, fps), frames)
    dip = transitions.find("dip").settings.model_validate(then.settings).model_dump()
    [hold] = hold_frames(dip["hold"], fps, covered)
    fade = {"way": "out", "colour": dip["colour"]}
    if "ease" in dip:
        fade["ease"] = dip["ease"]
    fading = covered - hold
    if (fade_out := dip.get("fade_out")) is not None:
        rising = round((fading - 1) * fade_out)
        fading = rising + 1 if rising else 0
    parts = [("fade", total - hold - fading, total - hold, fade)] if fading else []
    if hold or not fading:
        parts.append(("flat", total - max(hold, 1), total, {"colour": dip["colour"]}))
    return [
        effects.Use.model_validate(
            {
                "effect": name,
                "from": round(first / fps, 6),
                "to": round(stop / fps, 6),
                "settings": settings,
            }
        )
        for name, first, stop, settings in parts
    ]


def _segment(
    folder: Folder,
    clip: Clip,
    file: File,
    options: list[str],
    versions: Mapping[str, int | str],
    final: bool,
    skip_seconds: float = 0,
    over: Sequence[compose.Fed] = (),
    stabilising: Stabilising | None = None,
    make: SegmentMaker | None = None,
    between: timing.PicturesBetween | None = None,
) -> Path:
    shot = compose.Fed(clip.in_, file, skip_seconds, clip.speed, stabilising, between)
    fed = [shot, *over]
    timeout = 60 + 60 * (clip.out - clip.in_)
    return _make_fed_segment(folder, fed, options, versions, final, timeout, make)


def _name_of_original(file: File) -> str:
    assert file.video
    can_hold = held_pictures.can_hold_pictures(file.path, file.video)
    return f"{file.id}-held" if can_hold else file.id


class _Source(NamedTuple):
    played: tuple[Path, str, Speed]
    name: list[str]


def _source_of(folder: Folder, fed: compose.Fed, final: bool) -> _Source:
    direct = reads_original(fed.file, final)
    if direct:
        colour.check_lut(folder, fed.file)
    if fed.stabilising and fed.stabilising.made_once:
        video = fed.stabilising.made_once.video
        return _Source((video, "0", 1), [video.name])
    if fed.between:
        start = f"{fed.offset:.6f}"
        return _Source((fed.between.video, start, 1), [fed.between.video.name, start])
    path = original(folder, fed.file) if direct else ready_proxy(folder, fed.file)
    start = _start(fed.in_, fed.file, fed.offset, direct)
    # Originals can be renamed.
    return _Source(
        (path, start, fed.speed),
        [_name_of_original(fed.file) if direct else path.name, start],
    )


def footage_of(folder: Folder, file: File, final: bool) -> plates.Source:
    path, start, _ = _source_of(folder, compose.Fed(0.0, file, 0.0, 1), final).played
    return plates.Source(
        path,
        float(start),
        compose.converted(folder, file, final, in_eight_bits=False)[1],
        compose.source_size(folder, file, reads_original(file, final)),
    )


def _make_fed_segment(
    folder: Folder,
    fed: Sequence[compose.Fed],
    options: list[str],
    versions: Mapping[str, int | str],
    final: bool,
    timeout: float,
    make: SegmentMaker | None = None,
) -> Path:
    seeking: list[tuple[Path, str, Speed]] = []
    named: list[object] = []
    measured: list[tuple[Stabilising, Path, str]] = []
    for each in fed:
        source = _source_of(folder, each, final)
        path, start, _ = source.played
        seeking.append(source.played)
        if each.stabilising:
            measured.append((each.stabilising, path, start))
        named += source.name
    key = (
        [named, options, versions]
        if len(fed) > 1
        else [*named, options, *([versions] if versions else [])]
    )
    made = fingerprint(key).removeprefix("b2:")

    def make_what_it_reads() -> None:
        if _segment_file(folder, made).exists():
            return
        for stabilising, path, start in measured:
            _measure(folder, stabilising, path, start)
        for each in fed:
            if each.between:
                _make_pictures_between(folder, each.between)

    clips_read = [
        ClipRead(_size_read(folder, each, final), each.frames_shown) for each in fed
    ]
    reset = _clips_read_now.set(clips_read)
    try:
        return (make or _make_after)(
            make_what_it_reads, folder, made, seeking, options, timeout
        )
    finally:
        _clips_read_now.reset(reset)


def _size_read(folder: Folder, fed: compose.Fed, final: bool) -> tuple[int, int]:
    if fed.stabilising and fed.stabilising.made_once:
        return fed.stabilising.made_once.size
    if fed.between:
        return fed.between.size
    return compose.source_size(folder, fed.file, reads_original(fed.file, final))


def _end_card(
    folder: Folder,
    last: Path,
    size: tuple[int, int],
    fps: float,
    frames: int,
    encoding: list[str],
    chosen: Signoff,
) -> Path:
    look = [chosen.look, chosen.background]
    key = [last.name, size, fps, frames, encoding, look, signoff.VERSION]
    output = _segment_file(folder, fingerprint(key).removeprefix("b2:"))
    if not output.exists():
        refuse_links(output)
        signoff.encode_end_card(last, output, size, fps, frames, encoding, chosen)
    return output


def _segment_file(folder: Folder, made: str) -> Path:
    return folder.state / "cache/segments" / f"{made[:24]}.mp4"


def _make_after(
    make_what_it_reads: Callable[[], None],
    folder: Folder,
    made: str,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
) -> Path:
    make_what_it_reads()
    return _make_segment(folder, made, sources, options, timeout)


def _make_segment(
    folder: Folder,
    made: str,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
) -> Path:
    return _play_into(folder, _segment_file(folder, made), sources, options, timeout)


def _make_cell(
    suffix: str,
    make_what_it_reads: Callable[[], None],
    folder: Folder,
    made: str,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
) -> Path:
    make_what_it_reads()
    output = _segment_file(folder, made).with_suffix(suffix)
    return _play_into(folder, output, sources, options, timeout, PROCESSORS_A_CELL)


def _make_grey_still(
    make_what_it_reads: Callable[[], None],
    folder: Folder,
    made: str,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
) -> Path:
    make_what_it_reads()
    output = folder.state / "cache/mattes" / f"first-frame-{made[:24]}.mkv"
    return _play_into(folder, output, sources, options, timeout)


def _play_into(
    folder: Folder,
    output: Path,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
    processors: int = PROCESSORS_A_SHOT,
) -> Path:
    with made_by_one_thread(output) as is_made:
        if not is_made:
            _play_scene_into(folder, output, sources, options, timeout, processors)
    return output


def _play_scene_into(
    folder: Folder,
    output: Path,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
    processors: int,
) -> None:
    refuse_links(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    make = partial(
        run_tool,
        "ffmpeg",
        output=output,
        folder=folder.state,
        timeout=timeout,
        while_working=True,
    )
    with (
        _reading_shrunk_copies(folder, sources, options, timeout) as scene,
        room_for(memory_needed(scene.sizes, scene.options), processors),
    ):
        _play(folder, make, scene.sources, scene.options)


_room_for_copies = RoomOnDisk()


class _SceneRead(NamedTuple):
    sources: list[tuple[Path, str, Speed]]
    sizes: list[tuple[int, int]]
    options: list[str]


@contextmanager
def _reading_shrunk_copies(
    folder: Folder,
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    timeout: float,
) -> Iterator[_SceneRead]:
    clips_read = _clips_read_now.get()
    sizes = [each.size for each in clips_read]
    copies = shrunk_copies.copies_worth_making(clips_read, options)
    if not copies:
        yield _SceneRead(sources, sizes, options)
        return
    cache = folder.state / "cache"
    with tempfile.TemporaryDirectory(prefix="work-", dir=cache) as scratch:
        saved = []
        read = list(sources)
        for copy in copies:
            number = copy.number
            video = Path(scratch, f"{number}.mkv")
            with _room_for_copies.promised(cache, copy.bytes_on_disk) as fits:
                is_saved = fits and _save_copy(
                    folder, video, copy, sources[number], sizes[number], timeout
                )
            if is_saved:
                saved.append(copy)
                read[number] = video, "0", 1
                sizes[number] = copy.size
        yield _SceneRead(read, sizes, shrunk_copies.options_reading(saved, options))


def _save_copy(
    folder: Folder,
    video: Path,
    copy: ShrunkCopy,
    source: tuple[Path, str, Speed],
    source_size: tuple[int, int],
    timeout: float,
) -> bool:
    tags = colour_tags(source[0])
    if _loses_colour_in_matroska(tags):
        return False
    full_range = tags.get("color_range") == "pc"
    filters = copy.made_with + (KEEPING_FULL_RANGE if full_range else "")
    try:
        _save_pictures(
            folder,
            video,
            source,
            filters,
            copy.frames,
            timeout,
            source_size,
            full_range=full_range,
        )
    except ToolError:
        return False
    return True


def _loses_colour_in_matroska(tags: dict[str, str]) -> bool:
    # Matroska has no value for chroma at the bottom. ffmpeg 6.1 doesn't save the
    # brightness of the screen that a PQ clip was made on, and tonemap reads that.
    at_the_bottom = tags.get("chroma_location", "").startswith("bottom")
    return at_the_bottom or tags.get("color_transfer") == "smpte2084"


def _save_pictures(
    folder: Folder,
    video: Path,
    source: tuple[Path, str, Speed],
    filters: str,
    frames: int,
    timeout: float,
    source_size: tuple[int, int],
    *,
    full_range: bool,
) -> None:
    make = partial(
        run_tool,
        "ffmpeg",
        output=video,
        folder=folder.state,
        timeout=timeout,
        while_working=True,
    )
    levels = ["-color_range", "pc"] if full_range else []
    options = [
        *("-map", "0:V:0", "-an", "-vf", filters),
        *(*LOSSLESS, *levels),
        *("-frames:v", str(frames)),
    ]
    with room_for(memory_needed([source_size], [filters])):
        _play(folder, make, [source], options)


def _makers_of(between: timing.PicturesBetween, budget: MachineBudget) -> int:
    fit_in_memory = budget.memory / memory_needed(
        [between.source_size], [between.filters]
    )
    enough_to_make = between.frames // PICTURES_A_MAKER
    return int(
        min(MOST_MAKERS, processors_of_this_machine(), enough_to_make, fit_in_memory)
    )


def _count_pictures(video: Path) -> int:
    [count] = stream_values(video, "nb_read_packets", reading=["-count_packets"])
    return int(count)


def _made_by_several(folder: Folder, between: timing.PicturesBetween) -> bool:
    budget = budget_in_use.get()
    if not budget or not between.source.is_relative_to(folder.state):
        return False
    makers = _makers_of(between, budget)
    turns = timing.made_in_turns(between.filters, between.frames, makers)
    if not turns:
        return False
    room = tempfile.TemporaryDirectory(prefix="work-", dir=folder.state / "cache")

    def make(video: Path, filters: str) -> Path:
        options = ["-map", "0:V:0", "-an", "-vf", filters, *LOSSLESS]
        with room_for(memory_needed([between.source_size], [filters])):
            run_tool(
                "ffmpeg",
                *decoder(),
                *("-ss", between.start, "-i", between.source),
                *with_long_filters_in_files(folder, options),
                output=video,
                folder=folder.state,
                timeout=60 + 60 * between.frames,
                while_working=True,
            )
        return video

    with (
        budget.making_pictures(folder),
        room as made,
        ThreadPoolExecutor(len(turns.makers)) as threads,
    ):
        making = [
            threads.submit(copy_context().run, make, Path(made, f"{at}.mkv"), filters)
            for at, filters in enumerate(turns.makers)
        ]
        try:
            videos = [each.result() for each in making]
            # interleave needs the last picture of each maker twice, and the copy would
            # show if the clip ended before its shot.
            if sum(map(_count_pictures, videos)) != between.frames:
                return False
            run_tool(
                "ffmpeg",
                "-copyts",
                *(argument for video in videos for argument in ("-i", video)),
                *("-filter_complex", turns.joined, "-map", "[made]", *LOSSLESS),
                *("-frames:v", str(between.frames)),
                output=between.video,
                folder=folder.state,
                timeout=60 + between.frames,
                while_working=True,
            )
        except ToolError:
            threads.shutdown(cancel_futures=True)
            return False
        except BaseException as error:
            if not isinstance(error, Exception) and (stopped := tools.stop.get()):
                stopped.set()
            threads.shutdown(cancel_futures=True)
            raise
    return True


def _make_pictures_between(folder: Folder, between: timing.PicturesBetween) -> None:
    with made_by_one_thread(between.video) as is_made:
        if is_made:
            return
        refuse_links(between.video)
        between.video.parent.mkdir(parents=True, exist_ok=True)
        if _made_by_several(folder, between):
            return
        _save_pictures(
            folder,
            between.video,
            (between.source, between.start, between.speed),
            between.filters,
            between.frames,
            60 + 60 * between.frames,
            between.source_size,
            full_range=between.full_range,
        )


def _measure(
    folder: Folder, stabilising: Stabilising, source: Path, start: str
) -> None:
    if stabilising.made_once:
        _make_pictures_between(folder, stabilising.made_once)
    with made_by_one_thread(stabilising.trace) as is_made:
        if not is_made:
            _write_trace(folder, stabilising, source, start)


def _write_trace(
    folder: Folder, stabilising: Stabilising, source: Path, start: str
) -> None:
    steady.check_ready()
    if stabilising.held:
        _measure_against_held(folder, stabilising, stabilising.held, source, start)
        return
    with steady.writing(stabilising.trace) as result:
        options = [
            *("-map", "0:V:0", "-an"),
            *("-vf", stabilising.measuring_filters(result)),
            *("-frames:v", str(stabilising.reading.frames), "-f", "null"),
        ]
        with room_for(memory_needed([stabilising.picture_size], options)):
            _play(
                folder,
                partial(
                    run_tool,
                    "ffmpeg",
                    timeout=stabilising.measuring_timeout,
                    while_working=True,
                ),
                [(source, start, stabilising.speed)],
                options,
            )


def _measure_against_held(
    folder: Folder,
    stabilising: Stabilising,
    held: HeldPicture,
    source: Path,
    start: str,
) -> None:
    still = _held_picture(folder, stabilising, held, source)
    shown = _tracked_pictures(
        folder,
        stabilising,
        held,
        (source, start, stabilising.speed),
        stabilising.mean_filters + stabilising.timed(),
        stabilising.reading.frames,
    )
    moves = camera_hold.moves_from(still, shown)
    scale = held.size[0] / still.shape[1]
    with steady.writing(stabilising.trace) as result:
        camera_hold.write_moves(result, moves, scale, held.enlarge)


def _held_picture(
    folder: Folder, stabilising: Stabilising, held: HeldPicture, source: Path
) -> camera_hold.Gray:
    fps = stabilising.fps
    at_the_moment = source, held.start, 1
    frozen = compose.frozen(fps)
    pictures = _tracked_pictures(folder, stabilising, held, at_the_moment, frozen, 1)
    still: camera_hold.Gray = pictures[0]
    return still


def _tracked_pictures(
    folder: Folder,
    stabilising: Stabilising,
    held: HeldPicture,
    played: tuple[Path, str, Speed],
    timed: str,
    count: int,
) -> camera_hold.Gray:
    width, height = fit(*held.size, camera_hold.TRACKED_LONG_EDGE)

    def read(*options: str | Path) -> bytes:
        timeout = stabilising.measuring_timeout
        raw = run_tool("ffmpeg", *options, timeout=timeout, while_working=True)
        if not raw:
            raise ToolError(f"ffmpeg read no picture of {played[0].name}")
        return raw

    options = [
        *("-map", "0:V:0", "-an"),
        *("-vf", f"{timed}scale={width}:{height}:flags=area"),
        *("-frames:v", str(count), "-pix_fmt", "gray", "-f", "rawvideo"),
    ]
    with room_for(memory_needed([stabilising.picture_size], options)):
        raw: bytes = _play(folder, read, [played], options)
    pictures = np.frombuffer(raw, np.uint8)
    return pictures.reshape(-1, height, width)


def _play[Made](
    folder: Folder,
    make: Callable[..., Made],
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
) -> Made:
    seeking: list[str | Path] = []
    held = []
    for path, start, _ in sources:
        is_copy = path.is_relative_to(folder.state)
        held_start = None if is_copy else held_pictures.held_start(path, float(start))
        jump_to = f"{held_start.jump_to:.6f}" if held_start else start
        seeking += [*decoder(), "-ss", jump_to, "-i", path]
        held.append(held_start)
    making = any(timing.MAKING_FILTER in option for option in options)
    budget = budget_in_use.get()
    turn = budget.making_pictures if budget else turn_at_making_pictures
    with turn(folder) if making else nullcontext():
        return _play_or_from_the_start(folder, make, seeking, sources, options, held)


def _play_or_from_the_start[Made](
    folder: Folder,
    make: Callable[..., Made],
    seeking: list[str | Path],
    sources: list[tuple[Path, str, Speed]],
    options: list[str],
    held: list[held_pictures.HeldStart | None],
) -> Made:
    try:
        shown = held_pictures.with_held_starts(options, held)
        return make(*seeking, *with_long_filters_in_files(folder, shown))
    except ToolError:
        # The last picture can stay for seconds, as in a recording of a screen. A
        # jump into that finds no frame, so play each file from its start.
        slowed = []
        for _, start, speed in sources:
            if isinstance(speed, list):
                raise
            slowed.append(float(start) / speed)
        playing = [argument for path, _, _ in sources for argument in ("-i", path)]
        trimmed = [_trimmed(option, slowed) for option in options]
        return make(*playing, *with_long_filters_in_files(folder, trimmed))


def _trimmed(option: str, starts: list[float]) -> str:
    def trim(found: re.Match[str]) -> str:
        start = starts[int(found["source"] or 0)]
        return f"{found.group()},trim=start={start:.6f},setpts=PTS-STARTPTS"

    from_its_source = r"\[(?P<source>\d+):V:0\][^;]*?:start_time=0(?=,|$)"
    only_one_source = r"^(?P<source>)[^;\[]*?:start_time=0(?=,|$)"
    labelled = re.search(from_its_source, option)
    return re.sub(from_its_source if labelled else only_one_source, trim, option)


def _start(in_: float, file: File, offset: float, direct: bool) -> str:
    assert file.video
    # ffmpeg counts from the start of the file, which can be before the video's. With
    # fewer decimals, the cut can start one frame late.
    seconds = begin(in_, file.video) + (file.video.start if direct else 0) + offset
    return f"{max(0.0, seconds):.6f}"
