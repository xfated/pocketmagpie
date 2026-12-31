import math
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial
from itertools import accumulate, batched, groupby, pairwise
from pathlib import Path
from statistics import mode
from time import monotonic
from typing import TYPE_CHECKING, Any, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import effects, timing
from pocketmagpie.analyse import clip_features, load_shots, seconds_during
from pocketmagpie.assemble import (
    Clip,
    Head,
    Revision,
    begin,
    footage_runs_on,
    footage_span,
    load_revision,
    used_parts,
)
from pocketmagpie.beat_cuts import (
    CutOnBeat,
    beats_in_reel,
    cuts_of,
    hits_in_reel,
    nearest_off,
)
from pocketmagpie.chat import share_sheet
from pocketmagpie.collage import Cell, Collage
from pocketmagpie.colour import Grade, measure_tone
from pocketmagpie.comments import Comment, comments, describe
from pocketmagpie.compose import inner_size, surround_for
from pocketmagpie.cutouts import (
    HALF,
    CutoutsReport,
    IouSpread,
    Of,
    Point,
    Unjudged,
    exact_box,
    load_saved,
    made_when_missing,
    rounded,
)
from pocketmagpie.edit import (
    clip_and_file,
    moves_past_the_picture,
    show,
    starts_before_the_end,
)
from pocketmagpie.effects import Use, magpie
from pocketmagpie.framing import Box, Subject, can_find_subjects, view
from pocketmagpie.hard_moves import MAX_STILLS, evenly_drawn, note_drawn, shown_by
from pocketmagpie.health import ShortOfMemory
from pocketmagpie.held_pictures import ROUNDING_SECONDS, picture_times
from pocketmagpie.insets import Inset
from pocketmagpie.layer_words import GRADING_EFFECTS, LOOK_EFFECTS
from pocketmagpie.looks import Look, look_at, record_looks
from pocketmagpie.machines import cancellable, vetting
from pocketmagpie.moments import (
    Action,
    UnusedMoment,
    UsedSpan,
    footage,
    moment_actions,
    moment_rows,
    require_moments,
)
from pocketmagpie.notes import brief, waiting_fields
from pocketmagpie.picks import PickGaps, pick_gaps, wanted_moments
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips, kept_clips, proxy_fps, ready_proxy
from pocketmagpie.reference import (
    TIMEOUT_BASE_SECONDS,
    TIMEOUT_SECONDS_PER_SECOND,
    ReferenceShot,
    first_of_each_clip,
    reference_path,
)
from pocketmagpie.reference_check import (
    READ_ALL_WORDS,
    Compared,
    Moment,
    ReferenceCheck,
    WordReading,
    check_reference,
)
from pocketmagpie.render import (
    PlannedSize,
    Still,
    draws_with_text_engine,
    frame_options,
    planned_sizes,
    reel_frames,
    reel_frames_shared_with_drafts,
    render,
    render_inputs,
    render_lock,
    render_step,
    rendered,
    soft_zooms,
)
from pocketmagpie.scan import File, Video, moving_video, read_video
from pocketmagpie.scenes import Scene, clip_scenes
from pocketmagpie.song import load_song, song_path
from pocketmagpie.song_changes import ReelChange, beat_length, reel_changes
from pocketmagpie.sound.standing import sound_levels
from pocketmagpie.state import (
    PAGE_DRAWS,
    Busy,
    Director,
    Folder,
    Follow,
    Seconds,
    State,
    UserError,
    clip_fix,
    fingerprint,
    folder_settings,
    frame_at,
    replace_file,
    short_fingerprint,
)
from pocketmagpie.steadying import Matte
from pocketmagpie.to_fix import Brightness, CheckEntry, optional_notes, to_fix
from pocketmagpie.tools import ToolError, one_of_the_frames, run_tool
from pocketmagpie.vet import Place, Vetted, note_shown, vetted
from pocketmagpie.windows import plan, shot_frames
from pocketmagpie.zones import CHANGES_NOTHING, Filmed, lost_share, missing_cut_outs

if TYPE_CHECKING:
    from pocketmagpie.piece_landings import Landings

SHEET_PIXELS = 1200  # Claude pays for every pixel, and can't use many more.
CAPTION_PIXELS = 20
GAP_PIXELS = 4
GRADE_COLUMNS = 6
STILL_COUNT_ROUNDING = 1e-6
# On a 22 s reel with 10 known faults, a fresh viewer rated 8 as serious from stills
# this far apart and this large, and 5 from stills 0.25 s apart.
WHOLE_DRAFT_EVERY_SECONDS = 0.125
WHOLE_DRAFT_SHORT_SIDE = 240
WHOLE_DRAFT_STILLS_ON_A_SHEET = 16
WHOLE_DRAFT_SHEET_PIXELS = 1920
WHOLE_DRAFT_COLUMNS = 8
# Larger pictures are shrunk before Claude sees them.
MOTION_SHEET_PIXELS = 2000
MOTION_STILLS_ON_A_SHEET = 36
MOTION_MOST_STILLS = 144
MOTION_WIDEST_CELL = 320
MOTION_NARROWEST_CELL = 150

Picture = NDArray[np.uint8]
Crop = tuple[int, int, int, int]
SavedSubjects = Mapping[str, Sequence[Sequence[Subject]]]


class UncheckedCutout(State):
    id: str
    clip: str
    start: Seconds
    end: Seconds
    of: Of
    at: Point | None
    sheet: str
    empty_share: float
    jump: IouSpread | None


class FrameSheet(State):
    file: str
    length: float
    times: list[float]
    seconds: list[dict[str, float]]
    taken: str | None = Field(default=None, exclude_if=lambda taken: taken is None)
    next: str | None = Field(default=None, exclude_if=lambda step: step is None)
    cutouts: list[UncheckedCutout] = Field(
        default_factory=list, exclude_if=lambda cutouts: not cutouts
    )


def unchecked_cutouts(
    folder: Folder, unjudged: Mapping[str, Unjudged]
) -> list[UncheckedCutout]:
    return [_unchecked(folder, id, each) for id, each in unjudged.items()]


def _unchecked(folder: Folder, id: str, cutout: Unjudged) -> UncheckedCutout:
    report = cutout.report
    return UncheckedCutout(
        id=id,
        clip=report.clip,
        start=report.start,
        end=report.end,
        of=report.of,
        at=cutout.at,
        sheet=str(cutout_sheet(folder, report)),
        empty_share=report.empty_share,
        jump=report.jump,
    )


def _wall_time_where_filmed(file: File) -> str | None:
    if not file.taken or not file.wall_time_from_file:
        return None
    return file.taken.replace(tzinfo=None).isoformat(timespec="seconds")


def stills_needed(start: Seconds, end: Seconds, gap: Seconds) -> int:
    return math.ceil((end - start) / gap - STILL_COUNT_ROUNDING) + 1


def check_command(clip: str, start: Seconds, end: Seconds, gap: Seconds) -> str:
    pieces = 1
    while True:
        edges = [
            round(start + (end - start) * n / pieces, 3) for n in range(pieces + 1)
        ]
        counts = [stills_needed(first, last, gap) for first, last in pairwise(edges)]
        if max(counts) <= MAX_STILLS:
            break
        pieces += 1
    return " and ".join(
        f"pmag frames {clip} --start {first:g} --end {last:g} --count {count}"
        for (first, last), count in zip(pairwise(edges), counts, strict=True)
    )


class Stills(NamedTuple):
    frames: list[float]
    times: list[Seconds]
    reaches_end: bool


def _stills(
    clip: str,
    fps: float,
    length: Seconds,
    start: float,
    end: float | None,
    count: int,
) -> Stills:
    end = length if end is None else min(end, length)
    first = math.floor(start * fps + 1e-3)
    frame_count = math.ceil(length * fps - 1e-3)
    if start > end or first >= frame_count:
        raise UserError(
            f"There is no picture from {start:g} to {end:g} s. {clip} is {length:.2f} s "
            "long. Fix: change --start or --end."
        )
    last = max(first, math.ceil(end * fps - 1e-3) - 1)
    frames = evenly_drawn(first, last, count)
    return Stills(
        [float(frame) for frame in frames],
        [round(frame / fps, 3) for frame in frames],
        frames[-1] == frame_count - 1,
    )


def frame_sheet(
    folder: Folder,
    clip: str,
    *,
    start: float,
    end: float | None,
    count: int,
    counts_as_checked: bool = True,
) -> FrameSheet:
    file = _clip_file(folder, clip)
    assert file.video
    proxy = ready_proxy(folder, file)
    features = clip_features(folder, file)
    fps = proxy_fps(folder, file)
    length = min(file.video.duration, features.length)
    frames, times, reaches_end = _stills(clip, fps, length, start, end, count)
    columns, box = _grid(len(times), file.video.width, file.video.height)
    moments = [
        (proxy, _moment(frame, fps), f"{time:.2f}s")
        for frame, time in zip(frames, times, strict=True)
    ]
    drawn_from = short_fingerprint(
        [proxy.stem, times, columns, box, SHEET_PIXELS, CAPTION_PIXELS]
    )
    name = f"{times[0]:.2f}-{times[-1]:.2f}-{len(times)}-{drawn_from}.jpg"
    path = folder.state / "cache/sheets" / f"{file.id}-{name}"
    if path.is_symlink() or not path.is_file():
        replace_file(path, _jpg(_sheet(moments, columns, box)))
    if counts_as_checked:
        record_looks(folder, [look_at(file.id, times, 1 / fps, reaches_end)])
    seconds = [
        {"second": n}
        | features.seconds[n].model_dump()
        | features.tones[n].model_dump(exclude_none=True)
        for n in range(int(frames[0] / fps), int(frames[-1] / fps) + 1)
        if n < len(features.seconds) and n < len(features.tones)
    ]
    return FrameSheet(
        file=str(share_sheet(folder, path, f"{clip}-{name}")),
        length=length,
        times=times,
        seconds=seconds,
        taken=_wall_time_where_filmed(file),
    )


class CheckSpan(State):
    id: str
    clip: str
    start: Seconds
    end: Seconds


class CheckedMoment(CheckSpan):
    times: list[Seconds]


def moments_to_check(folder: Folder, ids: list[str]) -> list[CheckSpan]:
    require_moments(folder, ids)
    rows = moment_rows(folder, [], [], [])
    gone = [id for id in ids if id not in {row["id"] for row in rows}]
    if gone:
        raise UserError(
            f"The clip of {', '.join(gone)} is gone. Fix: pmag moments remove {gone[0]}"
        )
    return [
        CheckSpan(id=row["id"], clip=row["clip"], start=row["start"], end=row["end"])
        for row in rows
        if (row["id"] in ids if ids else not row["checked"])
    ]


class CheckSheet(State):
    file: str | None = None
    moments: list[CheckedMoment] = Field(default_factory=list)
    left: list[str] = Field(default_factory=list)
    too_long: dict[str, str] = Field(default_factory=dict)
    past_end: list[str] = Field(default_factory=list)


def _fitting(
    spans: list[CheckSpan], gap: Seconds
) -> tuple[list[CheckSpan], list[str], dict[str, str]]:
    shown: list[CheckSpan] = []
    too_long: dict[str, str] = {}
    left: list[str] = []
    room = MAX_STILLS
    for span in spans:
        needed = stills_needed(span.start, span.end, gap)
        if needed > MAX_STILLS:
            too_long[span.id] = check_command(span.clip, span.start, span.end, gap)
        elif needed <= room:
            shown.append(span)
            room -= needed
        else:
            left.append(span.id)
    return shown, left, too_long


def check_sheet(folder: Folder, spans: list[CheckSpan]) -> CheckSheet:
    gap = folder_settings(folder).checks.gap
    shown, left, too_long = _fitting(spans, gap)
    result = CheckSheet(left=left, too_long=too_long)
    cells: list[tuple[Path, float, str]] = []
    looks: list[Look] = []
    for span in shown:
        file = _clip_file(folder, span.clip)
        assert file.video
        proxy = ready_proxy(folder, file)
        fps = proxy_fps(folder, file)
        length = min(file.video.duration, clip_features(folder, file).length)
        count = stills_needed(span.start, span.end, gap)
        try:
            frames, times, reaches_end = _stills(
                span.clip, fps, length, span.start, span.end, count
            )
        except UserError:
            result.past_end.append(span.id)
            continue
        cells += [
            (proxy, _moment(frame, fps), f"{span.id} {time:.2f}s")
            for frame, time in zip(frames, times, strict=True)
        ]
        looks.append(look_at(file.id, times, 1 / fps, reaches_end))
        result.moments.append(CheckedMoment(**span.model_dump(), times=times))
    if not cells:
        return result
    columns = max(3, math.ceil(math.sqrt(len(cells))))
    side = SHEET_PIXELS // columns - CAPTION_PIXELS
    path = (
        folder.artifacts
        / "sheets"
        / f"check-{result.moments[0].id}-{result.moments[-1].id}-{len(cells)}.jpg"
    )
    replace_file(path, _jpg(_sheet(cells, columns, (side, side))))
    record_looks(folder, looks)
    result.file = str(share_sheet(folder, path))
    return result


class NumberedScene(Scene):
    scene: int


class SceneSheet(State):
    clip: str
    length: Seconds
    file: str
    stills: int
    scenes: list[NumberedScene]


def scene_sheet(folder: Folder, clip: str) -> SceneSheet:
    file = _clip_file(folder, clip)
    video = moving_video(file)
    proxy = ready_proxy(folder, file)
    fps = proxy_fps(folder, file)
    found = clip_scenes(folder, file)
    shown = found[:MAX_STILLS]
    columns, box = _grid(len(shown), video.width, video.height)
    moments = [
        (
            proxy,
            max(0, scene.still - 0.5 / fps),
            f"{scene.start:g}-{scene.end:g}s",
        )
        for scene in shown
    ]
    path = folder.artifacts / "sheets" / f"{clip}-scenes.jpg"
    replace_file(path, _jpg(_sheet(moments, columns, box)))
    return SceneSheet(
        clip=clip,
        length=found[-1].end,
        file=str(share_sheet(folder, path)),
        stills=len(shown),
        scenes=[
            NumberedScene(scene=number, **scene.model_dump())
            for number, scene in enumerate(found, 1)
        ],
    )


class DraftVideo(NamedTuple):
    video: Path
    size: PlannedSize
    fps: float
    length: Seconds


def _newest_drafts(folder: Folder) -> dict[str, DraftVideo]:
    videos = render(folder, final=False).files
    cut = load_revision(folder)
    found = {}
    for video, size in zip(videos, planned_sizes(folder, final=False), strict=True):
        fps = presets(folder).formats[size.format].fps
        length = _reel_length(cut, fps)
        found[size.format] = DraftVideo(Path(video), size, fps, length)
    return found


def newest_draft(folder: Folder) -> DraftVideo:
    return next(iter(_newest_drafts(folder).values()))


def draft_landings(
    folder: Folder, cut: Revision, video: Path, size: PlannedSize, fps: float
) -> "Landings":
    # piece_landings reads stills through this module, so a top import would be circular.
    from pocketmagpie import piece_landings

    seen_levels = folder_settings(folder).checks.piece_seen
    return piece_landings.measure(folder, cut, video, size, fps, seen_levels)


def newest_landings(folder: Folder) -> "Landings":
    from pocketmagpie import piece_landings

    if not piece_landings.has_pieces(load_revision(folder)):
        return piece_landings.Landings()
    video, size, fps, _ = newest_draft(folder)
    return draft_landings(folder, load_revision(folder), video, size, fps)


def draft_sheet(
    folder: Folder, *, start: float, end: float | None, count: int
) -> FrameSheet:
    video, size, fps, total = newest_draft(folder)
    frames, _, _ = _stills("The draft", fps, total, start, end, count)
    file, times = _video_stills(folder, Path(video), size, fps, frames, "draft")
    return FrameSheet(file=file, length=total, times=times, seconds=[])


ASK_A_VIEWER = (
    "Whoever built a move passes its own faults. Before you call it done, start a new "
    "viewer with only these files, no word about the plan, and fix every 6 and up that "
    "the plan doesn't ask for. Then draw what you fixed again, for another new viewer."
)
EDIT_STILLS_HOLD_THE_RENDER_LOCK = (
    "pmag frames is drawing stills of the edit. Fix: try again in a moment"
)


def edit_sheet(
    folder: Folder, *, start: float, end: float | None, count: int
) -> FrameSheet:
    cut = load_revision(folder)
    size, fps = _draft_format(folder)
    total = _reel_length(cut, fps)
    frames, times, _ = _stills("The edit", fps, total, start, end, count)
    wanted = [int(frame) for frame in frames]
    most_columns, box = whole_grid(size.width, size.height)
    columns = min(most_columns, len(wanted))
    shown_moves = shown_by(folder, cut, wanted)
    step = render_step(folder, final=False)
    with (
        cancellable(step.stamps),
        render_lock(folder, step, EDIT_STILLS_HOLD_THE_RENDER_LOCK),
        made_when_missing() as unjudged,
    ):
        stills = reel_frames_shared_with_drafts(folder, cut, size.format, wanted)
        moments = [
            (stills[frame].video, _moment(stills[frame].frame, fps), f"{time:.2f}s")
            for frame, time in zip(wanted, times, strict=True)
        ]
        picture = _sheet(moments, columns, box, columns * box[0])
    drawn = short_fingerprint(
        [(stills[frame].video.name, stills[frame].frame) for frame in wanted]
    )
    name = f"edit-{times[0]:.2f}-{times[-1]:.2f}-{len(times)}-{drawn}.jpg"
    file = write_sheet(folder, name, picture)
    note_drawn(folder, shown_moves, file)
    return FrameSheet(
        file=file,
        length=total,
        times=times,
        seconds=[],
        next=ASK_A_VIEWER,
        cutouts=unchecked_cutouts(folder, unjudged),
    )


class WholeDraft(State):
    files: list[str]
    length: Seconds
    every: Seconds
    next: str


def whole_frames(length: Seconds, fps: float) -> list[int]:
    end = math.ceil(length * fps - 1e-3)
    times = np.arange(0, length, WHOLE_DRAFT_EVERY_SECONDS)
    timed = [math.floor(time * fps + 1e-3) for time in times]
    return sorted({*(frame for frame in timed if frame < end), end - 1})


def whole_grid(width: int, height: int) -> tuple[int, tuple[int, int]]:
    scale = WHOLE_DRAFT_SHORT_SIDE / min(width, height)
    box = round(width * scale / 2) * 2, round(height * scale / 2) * 2
    fitting = WHOLE_DRAFT_SHEET_PIXELS // box[0]
    return max(1, min(WHOLE_DRAFT_COLUMNS, fitting)), box


def whole_draft_sheets(folder: Folder) -> WholeDraft:
    video, size, fps, length = newest_draft(folder)
    columns, box = whole_grid(size.width, size.height)
    files = []
    for number, frames in enumerate(
        batched(whole_frames(length, fps), WHOLE_DRAFT_STILLS_ON_A_SHEET), 1
    ):
        moments = [
            (video, _moment(frame, fps), f"{frame / fps:.2f}s") for frame in frames
        ]
        picture = _sheet(moments, columns, box, columns * box[0])
        files.append(write_sheet(folder, f"draft-whole-{number}.jpg", picture))
    return WholeDraft(
        files=files,
        length=length,
        every=WHOLE_DRAFT_EVERY_SECONDS,
        next=f"{ASK_A_VIEWER} A whole draft gets at most three viewers.",
    )


def reference_frames(
    folder: Folder, name: str, *, start: float, end: float | None, count: int
) -> FrameSheet:
    path, video = reference_path(folder, name)
    total = video.duration
    frames, _, _ = _stills(name, video.fps, total, start, end, count)
    file, times = _video_stills(
        folder, path, video, video.fps, frames, f"reference-{name}"
    )
    return FrameSheet(file=file, length=total, times=times, seconds=[])


def _draft_format(
    folder: Folder, cut: Revision | None = None, name: str | None = None
) -> tuple[PlannedSize, float]:
    sizes = planned_sizes(folder, final=False, cut=cut)
    size = next((each for each in sizes if name in (None, each.format)), None)
    if size is None:
        names = ", ".join(each.format for each in sizes)
        raise UserError(f"The edit has no format {name!r}. Fix: choose from {names}")
    return size, presets(folder).formats[size.format].fps


def _reel_length(cut: Revision, fps: float) -> Seconds:
    return frame_at(sum(clip.length for clip in cut.clips), fps) / fps


def _video_stills(
    folder: Folder,
    video: Path,
    size: PlannedSize | Video,
    fps: float,
    frames: Sequence[float],
    name: str,
) -> tuple[str, list[float]]:
    times = [round(frame / fps, 3) for frame in frames]
    columns, box = _grid(len(times), size.width, size.height)
    moments = [
        (video, _moment(frame, fps), f"{time:.2f}s")
        for frame, time in zip(frames, times, strict=True)
    ]
    path = (
        folder.artifacts
        / "sheets"
        / f"{name}-{times[0]:.2f}-{times[-1]:.2f}-{len(times)}.jpg"
    )
    replace_file(path, _jpg(_sheet(moments, columns, box)))
    return str(share_sheet(folder, path)), times


LIGHT_SAMPLE_PIXELS = 64
SPOT_PIXELS = 960
SPOT_RED = (0, 0, 255)


def compare_draft(
    folder: Folder, name: str, starts_at: Seconds | None
) -> ReferenceCheck:
    reference_path(folder, name)
    video, _, fps, length = newest_draft(folder)
    cut = load_revision(folder)
    reading = _reading_for_a_while(folder)
    return _against_reference(folder, cut, video, fps, length, name, starts_at, reading)


WORDS_ARE_ITS_OWN = (
    "follow is {follow} in the brief, so the words of the edit are its own and were not "
    "compared. Only exactly compares them."
)
NO_WORDS_IN_THE_EDIT = (
    "The edit draws no words, so none were compared. pmag reference {name} lists the "
    "words of {name}."
)


def _reading_for_a_while(folder: Folder) -> WordReading:
    seconds = folder_settings(folder).checks.reading_seconds
    return WordReading(stop_at=monotonic() + seconds)


def _draws_words(cut: Revision) -> bool:
    return draws_with_text_engine(cut) or any(
        use.effect in ("map", "screen") for use in cut.effects
    )


def _brief_comparison(
    folder: Folder, cut: Revision, video: Path, fps: float, length: Seconds
) -> ReferenceCheck | None:
    wishes = brief(folder)
    name = wishes.reference
    if not name:
        return None
    try:
        reference_path(folder, name)
    except UserError:
        return None
    if wishes.follow in (Follow.feel, Follow.scenes):
        reading = WordReading(
            why_skipped=WORDS_ARE_ITS_OWN.format(follow=wishes.follow)
        )
    elif not _draws_words(cut):
        reading = WordReading(why_skipped=NO_WORDS_IN_THE_EDIT.format(name=name))
    else:
        reading = _reading_for_a_while(folder)
    return _against_reference(folder, cut, video, fps, length, name, None, reading)


def _against_reference(
    folder: Folder,
    cut: Revision,
    video: Path,
    fps: float,
    length: Seconds,
    name: str,
    starts_at: Seconds | None,
    reading: WordReading = READ_ALL_WORDS,
) -> ReferenceCheck:
    found = check_reference(folder, name, cut, video, fps, length, starts_at, reading)
    moments = _one_for_each_frame(found.moments, fps)
    files = [
        _side_by_side_sheet(folder, found, video, fps, group, number)
        for number, group in enumerate(batched(moments, MAX_STILLS // 2), 1)
    ]
    return found.check.model_copy(update={"sheets": files})


class Pair(NamedTuple):
    frame: int
    reel: Seconds
    words: list[str]


def _one_for_each_frame(moments: Sequence[Moment], fps: float) -> list[Pair]:
    pairs: dict[int, Pair] = {}
    for moment in moments:
        # The first draft frame from the moment on, so that it doesn't show the frame
        # before a word. A moment is rounded to a millisecond.
        frame = math.ceil((moment.reel - 0.001) * fps)
        pair = pairs.setdefault(frame, Pair(frame, moment.reel, []))
        pair.words.append(moment.word)
    return sorted(pairs.values())


def _side_by_side_sheet(
    folder: Folder,
    found: Compared,
    draft: Path,
    fps: float,
    pairs: Sequence[Pair],
    number: int,
) -> str:
    drafted = read_video(draft)
    assert drafted
    columns, _ = _grid(2 * len(pairs), drafted.width, drafted.height)
    columns += columns % 2
    width = SHEET_PIXELS // columns - GAP_PIXELS
    box = width, round(width * drafted.height / drafted.width)
    cells = []
    for frame, moment, words in pairs:
        reel = frame / fps
        sides = [
            (
                " ".join(["ref", *filter(None, words)]),
                found.reference,
                found.video,
                moment - found.reference_reel,
            ),
            (f"draft {reel:.2f}s", draft, drafted, reel),
        ]
        for caption, path, video, time in sides:
            last = round(video.duration * video.fps) - 1
            shown = min(max(round(time * video.fps), 0), last)
            picture = _thumbnail(path, _moment(shown, video.fps), box)
            cells.append((caption, picture))
    name = f"against-{found.check.name}-{number}.jpg"
    return write_sheet(folder, name, _cells(cells, columns, box))


def comment_view(folder: Folder, comment: Comment) -> dict[str, Any]:
    shown = describe(folder, comment)
    if comment.x is None:
        return shown
    return shown | {"still": _spot_still(folder, comment)}


def _spot_still(folder: Folder, comment: Comment) -> str | None:
    assert comment.x is not None and comment.y is not None and comment.format
    head = Head(alternative=comment.alternative, revision=comment.revision)
    video = _draft_of(folder, head, comment.format)
    if video is None:
        return None
    if comment.format not in (formats := presets(folder).formats):
        return None
    fps = formats[comment.format].fps
    time = max(0, (round(comment.start * fps) - 0.5) / fps)
    picture = _whole_frame(video, time)
    if picture is None:
        return None
    _mark(picture, comment.x, comment.y)
    path = folder.artifacts / "sheets" / f"comment-{comment.id}.jpg"
    replace_file(path, _jpg(picture))
    return str(share_sheet(folder, path))


def _whole_frame(video: Path, time: float) -> Picture | None:
    fit = f"scale='min({SPOT_PIXELS},iw)':'min({SPOT_PIXELS},ih)'"
    fit += ":force_original_aspect_ratio=decrease"
    try:
        raw = run_tool(
            "ffmpeg",
            *("-ss", f"{time:.6f}", "-i", video, "-vf", fit),
            *("-frames:v", "1", "-f", "image2pipe", "-c:v", "png"),
        )
    except ToolError:
        return None
    if not raw:
        return None
    picture = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    return None if picture is None else picture.astype(np.uint8)


def _mark(picture: Picture, x: float, y: float) -> None:
    height, width = picture.shape[:2]
    centre = (round(x * (width - 1)), round(y * (height - 1)))
    radius = max(6, min(width, height) // 25)
    cv2.circle(picture, centre, radius, (255, 255, 255), 5, cv2.LINE_AA)
    cv2.circle(picture, centre, radius, SPOT_RED, 2, cv2.LINE_AA)
    cv2.circle(picture, centre, max(3, radius // 4), SPOT_RED, -1, cv2.LINE_AA)


class MomentsSheet(State):
    file: str
    times: list[float]


class CutShort(State):
    shot: int
    clip: str
    ends: Seconds
    what: str
    source: str
    sure: bool
    start: Seconds
    end: Seconds
    missing: Seconds
    people: bool | None


class SongPart(State):
    start: Seconds
    end: Seconds
    change: ReelChange | None
    cut: Seconds | None
    on_screen: list[str]
    shots: int
    shortest: Seconds | None
    longest: Seconds | None
    average: Seconds | None


class ReviewPack(State):
    revision: str
    length: Seconds
    video: str
    warnings: list[str]
    to_fix: list[CheckEntry]
    optional_notes: list[CheckEntry]
    shots_sheet: str
    moments_sheet: MomentsSheet
    song_start: float | None
    song_delay: float | None
    shots: list[dict[str, Any]]
    cuts: list[CutOnBeat]
    cut_short: list[CutShort]
    song_parts: list[SongPart]
    clips_used: int
    usable_clips: int
    unused_moments: list[UnusedMoment]
    effects: list[dict[str, Any]]
    insets: list[dict[str, Any]]
    mix: dict[str, Any]
    sounds: list[dict[str, Any]]
    open_comments: list[dict[str, Any]]
    kept_comments: list[dict[str, Any]]
    reference: ReferenceCheck | None = None
    picks: PickGaps
    brief_waiting: list[str] = Field(default=[], exclude_if=lambda found: not found)


def spread_frames(frames: list[int]) -> list[int]:
    found = sorted(set(frames))
    if len(found) <= MAX_STILLS:
        return found
    kept = np.linspace(0, len(found) - 1, MAX_STILLS).round().astype(int)
    return [found[index] for index in kept]


def moment_frames(cut: Revision, fps: float, footage: dict[str, Seconds]) -> list[int]:
    counts, borders = shot_frames(cut.clips, fps)
    total = borders[-1]
    wanted = [0, total - 1]
    kept, _ = plan(cut.clips, counts, fps, footage)
    for number, joined in kept.items():
        first = borders[number + 1] - joined.before
        wanted.append(first + joined.frames // 2)
        if cut.clips[number].then.transition == "dip":
            wanted += [max(first - 1, 0), min(first + joined.frames, total - 1)]
    placed: list[Use | Inset] = [*cut.effects, *cut.insets]
    for use in placed:
        shown = effects.frames_between(use.from_, min(use.to, total / fps), fps)
        if shown:
            wanted.append(shown.start + len(shown) // 2)
    return spread_frames(wanted)


def _run_ends(clips: list[Clip]) -> list[tuple[int, Clip]]:
    ends: list[tuple[int, Clip]] = []
    for number, clip in enumerate(clips, 1):
        if clip.freeze:
            continue
        if ends and footage_runs_on(ends[-1][1], clip):
            ends[-1] = (number, clip)
        else:
            ends.append((number, clip))
    return ends


def _unseen(shot: Clip, action: Action) -> Seconds:
    speed = timing.speed_at(shot.speed, shot.length)
    return round((action.end - shot.out) / speed, 3)


def _people_in(action: Action, subjects: SavedSubjects) -> bool | None:
    if action.names_people:
        return True
    seconds = subjects.get(action.file)
    if not can_find_subjects() or not seconds:
        return None
    during = seconds_during(list(seconds), action.start, action.end)
    return any(subject.kind == "person" for second in during for subject in second)


def cut_short(
    cut: Revision,
    actions: Sequence[Action],
    margin: Seconds,
    subjects: SavedSubjects,
) -> list[CutShort]:
    in_order = sorted(actions, key=lambda each: each.start)
    return [
        CutShort(
            shot=number,
            clip=last.shot,
            ends=last.out,
            what=action.what,
            source=action.source,
            sure=action.sure,
            start=action.start,
            end=action.end,
            missing=_unseen(last, action),
            people=_people_in(action, subjects),
        )
        for number, last in _run_ends(cut.clips)
        if not last.reverse
        for action in in_order
        if action.file == last.file
        and action.start < last.out
        and _unseen(last, action) > margin
    ]


def _saved_subjects(folder: Folder) -> SavedSubjects:
    try:
        return load_shots(folder).subjects
    except UserError:
        return {}


def _on_the_reel[Placing: (Use, Inset, Collage)](
    items: Sequence[Placing], cut: Revision, fps: float
) -> list[tuple[int, Placing]]:
    total = _reel_length(cut, fps)
    return [
        (number, each)
        for number, each in enumerate(items, 1)
        if starts_before_the_end(each.from_, total, fps)
    ]


def _started_on_screen(
    cut: Revision, fps: float, lengths: dict[str, Seconds]
) -> list[tuple[Seconds, str]]:
    counts, borders = shot_frames(cut.clips, fps)
    joined, _ = plan(cut.clips, counts, fps, lengths)
    transitions = [
        (borders[number + 1] / fps, cut.clips[number].then.transition)
        for number in joined
    ]
    effects_used = [
        (use.from_, use.effect) for _, use in _on_the_reel(cut.effects, cut, fps)
    ]
    insets = [
        (each.from_, f"inset {n}") for n, each in _on_the_reel(cut.insets, cut, fps)
    ]
    collages = [
        (each.from_, f"collage {n}") for n, each in _on_the_reel(cut.collages, cut, fps)
    ]
    return [*transitions, *effects_used, *insets, *collages]


def song_parts(
    cut: Revision,
    changes: Sequence[ReelChange],
    beat: Seconds,
    fps: float,
    lengths: dict[str, Seconds],
) -> list[SongPart]:
    length = _reel_length(cut, fps)
    inside = [(each.reel, each) for each in changes if each.reel is not None]
    edges = [(0.0, None), *((at, each) for at, each in inside if 0 < at < length)]
    ends = [*(at for at, _ in edges[1:]), length]
    _, borders = shot_frames(cut.clips, fps)
    starts = [border / fps for border in borders[:-1]]
    cuts = starts[1:]
    on_screen = _started_on_screen(cut, fps, lengths)
    a_frame = 1 / fps
    parts = []
    for (start, change), end in zip(edges, ends, strict=True):
        shown = [
            round(clip.length, 3)
            for clip, at in zip(cut.clips, starts, strict=True)
            if start - a_frame < at and (end == length or at <= end - a_frame)
        ]
        near = [
            name
            for at, name in on_screen
            if change and abs(at - start) <= beat + a_frame
        ]
        parts.append(
            SongPart(
                start=start,
                end=end,
                change=change,
                cut=nearest_off(cuts, start) if change else None,
                on_screen=list(dict.fromkeys(near)),
                shots=len(shown),
                shortest=min(shown, default=None),
                longest=max(shown, default=None),
                average=round(sum(shown) / len(shown), 3) if shown else None,
            )
        )
    return parts


def _song_parts(
    folder: Folder, cut: Revision, fps: float, lengths: dict[str, Seconds]
) -> tuple[list[SongPart], Seconds]:
    heard = reel_changes(folder) if song_path(folder).exists() else []
    beat = beat_length(load_song(folder).beats) if heard else 0
    return song_parts(cut, heard, beat, fps, lengths), beat


def used_spans(cut: Revision, fps: float) -> list[UsedSpan]:
    insets = [inset for _, inset in _on_the_reel(cut.insets, cut, fps)]
    cells = [
        cell
        for _, collage in _on_the_reel(cut.collages, cut, fps)
        for cell in collage.cells
    ]
    shown: list[Clip | Inset | Cell] = [*cut.clips, *insets, *cells]
    return [(each.file, *footage_span(each)) for each in shown]


def without_the_reason(shot: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in shot.items() if name != "why"}


def review_pack(folder: Folder, events: Sequence[Action]) -> ReviewPack:
    rendered = render(folder, final=False)
    cut = load_revision(folder)
    size, fps = _draft_format(folder)
    footage_lengths = {
        file.id: file.video.duration for file in clips(folder) if file.video
    }
    shown = cut.model_copy(
        update={"effects": magpie.shown_uses(cut.effects, presets(folder))}
    )
    file, times = _video_stills(
        folder,
        Path(rendered.files[0]),
        size,
        fps,
        moment_frames(shown, fps, footage_lengths),
        "review",
    )
    edit = show(folder)
    used = footage(folder, used_spans(cut, fps))
    checks = folder_settings(folder).checks
    short = cut_short(
        cut,
        [*moment_actions(folder), *events],
        checks.cut_short,
        _saved_subjects(folder),
    )
    parts, beat = _song_parts(folder, shown, fps, footage_lengths)
    reference = _brief_comparison(
        folder, cut, Path(rendered.files[0]), fps, _reel_length(cut, fps)
    )
    open_comments = [
        comment_view(folder, each) for each in comments(folder) if each.is_open
    ]
    reel_ends = list(accumulate(clip.length for clip in cut.clips))
    warnings = [
        *rendered.warnings,
        *moves_past_the_picture(folder, cut.clips, reel_ends),
    ]
    soft = soft_zooms(folder, cut.clips, cut.insets, cut.collages, cut.settings)
    light = None
    try:
        light = brightness(folder, cut, Path(rendered.files[0]))
    except (Busy, ShortOfMemory) as error:
        warnings.append(f"The light of the draft was not measured. {error}")
    landings = None
    try:
        landings = draft_landings(folder, cut, Path(rendered.files[0]), size, fps)
    except (Busy, ShortOfMemory) as error:
        warnings.append(f"The landings of the draft were not measured. {error}")
    unused_moments = wanted_moments(folder, used.unused_moments)
    scenes_may_return = brief(folder).director is not Director.story_first
    levels = sound_levels(folder)
    return ReviewPack(
        brief_waiting=waiting_fields(folder),
        picks=pick_gaps(folder, used_parts(cut)),
        revision=f"{cut.revision}{cut.alternative}",
        length=_reel_length(cut, fps),
        video=rendered.files[0],
        warnings=warnings,
        to_fix=to_fix(
            cut,
            fps,
            footage_lengths,
            checks,
            beat=beat,
            warnings=warnings,
            song_parts=parts,
            cut_short=short,
            open_comments=open_comments,
            vetted=vetted(folder),
            warning_shots={each.text: each.shots for each in soft},
            reference=reference,
            sound_levels=levels.sounds,
            voice_levels=levels.voices,
            brightness=light,
            landings=landings,
            scenes_may_return=scenes_may_return,
        ),
        optional_notes=optional_notes(
            shown,
            fps,
            footage_lengths,
            checks,
            song_parts=parts,
            unused_moments=unused_moments,
            hits=hits_in_reel(folder, cut.settings.song),
            beats=beats_in_reel(folder, cut.settings.song),
            reference=reference,
            clip_names={file.id: file.clip for file in clips(folder) if file.clip},
            landings=landings,
            scenes_may_return=scenes_may_return,
        ),
        shots_sheet=str(
            contact_sheet(
                folder, top=MAX_STILLS, draft=True, video=Path(rendered.files[0])
            )
        ),
        moments_sheet=MomentsSheet(file=file, times=times),
        song_start=edit.get("song_start"),
        song_delay=edit.get("song_delay"),
        shots=[without_the_reason(shot) for shot in edit["clips"]],
        cuts=cuts_of(folder, cut, fps),
        cut_short=short,
        song_parts=parts,
        clips_used=used.clips_used,
        usable_clips=used.usable_clips,
        unused_moments=unused_moments,
        effects=edit.get("effects", []),
        insets=edit.get("insets", []),
        mix=edit.get("mix", {}),
        sounds=edit.get("sounds", []),
        open_comments=open_comments,
        kept_comments=[
            comment_view(folder, each)
            for each in comments(folder)
            if each.is_kept and not each.is_open
        ],
        reference=reference,
    )


STILLS_ON_A_VET_SHEET = 12
VET_COLUMNS = 4
CHANGED_LEVELS = 24
SPECK_PIXELS = 24
CROP_MARGIN = 0.15
NEARLY_THE_WHOLE_PICTURE = 0.8
MOST_ENLARGED = 2
VET_GREY = 128
SHOWS_NOTHING = "shows nothing: the draft is the same without it"


class VetPlace(State):
    id: str
    kind: str
    at: Seconds
    shots: list[int]
    what: str
    sheet: str
    format: str | None = None
    off_by: Seconds | None = None
    off_hit: Seconds | None = None


class VetSheets(State):
    places: list[VetPlace]
    sheets: list[str]
    left: int
    unpaired: list[str] = Field(default_factory=list, exclude=True)


def places_left(left: int) -> str:
    named = "1 place is" if left == 1 else f"{left} places are"
    return f"{named} left. Run pmag vet again."


def vet_sheets(
    folder: Folder,
    *,
    show_all: bool,
    since: float | None = None,
    draw_pairs: bool = True,
    leave_for_later: Collection[str] = (),
) -> VetSheets:
    seconds = folder_settings(folder).checks.vet_seconds
    deadline = (monotonic() if since is None else since) + seconds
    drafts = _newest_drafts(folder)
    cut = load_revision(folder)
    every = vetted(folder)
    wanted = [each for each in every if show_all or each.verdict is None]
    sheet_of, shows_nothing = _draw_sheets(
        folder,
        cut,
        drafts,
        wanted,
        deadline if draw_pairs else None,
        leave_for_later,
    )
    given = [each for each in wanted if each.place.id in sheet_of]
    several = len({each.place.format for each in every}) > 1
    places = []
    for each in given:
        place = each.place
        beats: dict[str, Any] = {"format": place.format} if several else {}
        if place.off_by is not None:
            beats |= {"off_by": place.off_by, "off_hit": place.off_hit}
        nothing = f"; {SHOWS_NOTHING}" if place.id in shows_nothing else ""
        places.append(
            VetPlace(
                id=place.id,
                kind=place.kind,
                at=round(place.at, 3),
                shots=place.shots,
                what=place.what + nothing,
                sheet=sheet_of[place.id],
                **beats,
            )
        )
    note_shown(folder, [each.fingerprint for each in given])
    return VetSheets(
        places=places,
        sheets=list(dict.fromkeys(sheet_of[each.place.id] for each in given)),
        left=len(wanted) - len(given),
        unpaired=[each.fingerprint for each in wanted if each.place.id not in sheet_of],
    )


def _draw_sheets(
    folder: Folder,
    cut: Revision,
    drafts: Mapping[str, DraftVideo],
    wanted: list[Vetted],
    deadline: float | None,
    leave_for_later: Collection[str],
) -> tuple[dict[str, str], set[str]]:
    sheet_of: dict[str, str] = {}
    shows_nothing: set[str] = set()
    for name, draft in drafts.items():
        stills = [
            each
            for each in wanted
            if each.place.format == name and not each.place.removable
        ]
        for group in _sheets_of_places(stills):
            path = _still_sheet(folder, draft, group)
            sheet_of |= {each.place.id: path for each in group}
    paired = [each for each in wanted if each.place.removable]
    undrawn = [
        each
        for each in paired
        if each.fingerprint not in leave_for_later
        and not _drawn_pair_sheet(folder, each)
    ]
    if undrawn and deadline is not None:
        _draw_pair_sheets(folder, cut, drafts, undrawn, deadline)
    for each in paired:
        drawn = _drawn_pair_sheet(folder, each)
        if not drawn:
            continue
        sheet_of[each.place.id] = str(share_sheet(folder, drawn))
        if drawn == _pair_sheet_path(folder, each, shows=False):
            shows_nothing.add(each.place.id)
    return sheet_of, shows_nothing


def _sheets_of_places(places: list[Vetted]) -> list[list[Vetted]]:
    groups: list[list[Vetted]] = []
    room = 0
    for each in places:
        if len(each.place.frames) > room:
            groups.append([])
            room = STILLS_ON_A_VET_SHEET
        groups[-1].append(each)
        room -= len(each.place.frames)
    return groups


def _still_captions(place: Place) -> list[str]:
    count = len(place.frames)
    if place.kind == "cut":
        return ["before", "after"]
    if place.kind == "transition":
        return ["before", *(f"in {n}" for n in range(1, count - 1)), "after"]
    return [""] * count


def _still_sheet(folder: Folder, draft: DraftVideo, group: list[Vetted]) -> str:
    video, size, fps, _ = draft
    width = SHEET_PIXELS // VET_COLUMNS - GAP_PIXELS
    box = width, round(width * size.height / size.width)
    # Scaled to the box with no padding, which would look like a black edge of the reel.
    filled = ["-vf", f"scale={box[0]}:{box[1]}"]
    cells = [
        (
            f"{each.place.id} {frame / fps:.2f}s {caption}",
            first_frame(video, _moment(frame, fps), filled, box),
        )
        for each in group
        for frame, caption in zip(
            each.place.frames, _still_captions(each.place), strict=True
        )
    ]
    key = short_fingerprint([each.fingerprint for each in group])
    path = folder.artifacts / "sheets" / f"vet-{group[0].place.id}-{key}.jpg"
    replace_file(path, _jpg(_cells(cells, VET_COLUMNS, box, VET_GREY)))
    return str(share_sheet(folder, path))


VET_HOLDS_THE_RENDER_LOCK = (
    "pmag vet is drawing a place of the draft. Fix: try again in a moment"
)


def _draw_pair_sheets(
    folder: Folder,
    cut: Revision,
    drafts: Mapping[str, DraftVideo],
    undrawn: list[Vetted],
    deadline: float,
) -> None:
    step = render_step(folder, final=False)
    in_turn = partial(render_lock, folder, step, VET_HOLDS_THE_RENDER_LOCK)
    with cancellable(step.stamps), vetting(step.stamps):
        for number, each in enumerate(undrawn):
            if number and monotonic() >= deadline:
                return
            place = each.place
            try:
                with in_turn():
                    without = _stills_without(folder, cut, place)
                with in_turn():
                    alike = reel_frames(folder, cut, place.format, place.frames)
            except Busy:
                if not number:
                    raise
                return
            _draw_pair_sheet(folder, without, alike, drafts[place.format], each)


def _stills_without(folder: Folder, cut: Revision, place: Place) -> dict[int, Still]:
    assert place.removable
    kind, number = place.removable
    uses = getattr(cut, kind)
    fewer = uses[:number] + uses[number + 1 :]
    changed = cut.model_copy(update={kind: fewer})
    return reel_frames(folder, changed, place.format, place.frames)


def changed_box(one: Picture, other: Picture) -> Crop | None:
    difference = cv2.absdiff(one, other).max(axis=2)
    changed = (cv2.blur(difference, (3, 3)) > CHANGED_LEVELS).astype(np.uint8)
    _, _, found, _ = cv2.connectedComponentsWithStats(changed)
    kept = [each for each in found[1:] if each[cv2.CC_STAT_AREA] >= SPECK_PIXELS]
    if not kept:
        return None
    return _around(
        [
            (x, y, x + wide, y + high)
            for x, y, wide, high, _ in map(np.ndarray.tolist, kept)
        ]
    )


def _around(boxes: Sequence[Crop]) -> Crop:
    lefts, tops, rights, bottoms = zip(*boxes, strict=True)
    return min(lefts), min(tops), max(rights), max(bottoms)


def parts_to_show(boxes: Sequence[Crop], width: int, height: int) -> list[Crop]:
    whole = (0, 0, width, height)
    if not boxes:
        return [whole]
    left, top, right, bottom = _around(boxes)
    across = math.ceil((right - left) * CROP_MARGIN)
    down = math.ceil((bottom - top) * CROP_MARGIN)
    left, top = max(0, left - across), max(0, top - down)
    right, bottom = min(width, right + across), min(height, bottom + down)
    share = (right - left) * (bottom - top) / (width * height)
    if share < NEARLY_THE_WHOLE_PICTURE:
        return [(left, top, right, bottom)]
    return [(0, 0, width, height // 2), (0, height // 2, width, height)]


def _pair_pane(count: int, size: tuple[int, int]) -> tuple[int, tuple[int, int]]:
    columns, (wide, high) = _pane_grid(count, size)
    rows = math.ceil(count / columns)
    scale = min(
        1.0,
        SHEET_PIXELS / (rows * (CAPTION_PIXELS + high)),
        MOST_ENLARGED * size[0] / wide,
    )
    return columns, (max(1, int(wide * scale)), max(1, int(high * scale)))


def _pair_sheet_path(folder: Folder, each: Vetted, *, shows: bool) -> Path:
    key = short_fingerprint(each.fingerprint)
    ending = "" if shows else "-nothing"
    return folder.artifacts / "sheets" / f"vet-pair-{key}{ending}.jpg"


def _drawn_pair_sheet(folder: Folder, each: Vetted) -> Path | None:
    paths = [_pair_sheet_path(folder, each, shows=shows) for shows in (True, False)]
    return next((path for path in paths if path.exists()), None)


def still_picture(still: Still, size: PlannedSize, fps: float) -> Picture:
    whole = size.width, size.height
    return first_frame(still.video, _moment(still.frame, fps), [], whole)


def _draw_pair_sheet(
    folder: Folder,
    without: Mapping[int, Still],
    alike: Mapping[int, Still],
    draft: DraftVideo,
    each: Vetted,
) -> None:
    video, size, fps, _ = draft
    whole = size.width, size.height

    def picture(still: Still) -> Picture:
        return still_picture(still, size, fps)

    frames = each.place.frames
    with ThreadPoolExecutor() as threads:
        plain = threads.map(picture, [without[frame] for frame in frames])
        drafted = threads.map(picture, [Still(video, frame) for frame in frames])
        redrawn = threads.map(picture, [alike[frame] for frame in frames])
    pictures = list(zip(plain, drafted, strict=True))
    # The draft is encoded in longer pieces, so its own noise would count as a change.
    changes = [
        changed_box(without_it, with_it)
        for (without_it, _), with_it in zip(pictures, redrawn, strict=True)
    ]
    boxes = [box for box in changes if box]
    parts = parts_to_show(boxes, *whole)
    left, top, right, bottom = parts[0]
    columns, pane = _pair_pane(len(pictures) * len(parts), (right - left, bottom - top))
    cells = []
    for frame, pair in zip(frames, pictures, strict=True):
        for number, (left, top, right, bottom) in enumerate(parts):
            half = "" if len(parts) == 1 else (" top", " bottom")[number]
            panes = [
                cv2.resize(
                    picture[top:bottom, left:right],
                    pane,
                    interpolation=cv2.INTER_AREA
                    if pane[0] < right - left
                    else cv2.INTER_CUBIC,
                )
                for picture in pair
            ]
            caption = f"+{(frame - frames[0]) / fps:.2f}s{half} without | with"
            without_it, with_it = panes
            cells.append((caption, _side_by_side(without_it, with_it, VET_GREY)))
    path = _pair_sheet_path(folder, each, shows=bool(boxes))
    both = 2 * pane[0] + GAP_PIXELS, pane[1]
    replace_file(path, _jpg(_cells(cells, columns, both, VET_GREY)))


def contact_sheet(
    folder: Folder, *, top: int, draft: bool, video: Path | None = None
) -> Path:
    moments: list[tuple[Path, float, str]] = []
    if draft:
        video = video or Path(render(folder, final=False).files[0])
        time = 0.0
        for clip in load_revision(folder).clips:
            length = clip.length
            moments.append((Path(video), time + length / 2, f"{clip.shot} {time:.1f}s"))
            time += length
    else:
        files = {file.id: file for file in kept_clips(folder)}
        shots = load_shots(folder).shots
        for shot in [shot for shot in shots if shot.file in files][:top]:
            proxy = ready_proxy(folder, files[shot.file])
            middle = (shot.in_ + shot.out) / 2
            moments.append((proxy, middle, f"{shot.id} {shot.total:.2f}"))
    if not moments:
        raise UserError("There are no shots to show. Fix: add clips to the project.")
    path = folder.artifacts / "sheets" / f"{'draft' if draft else 'top'}.jpg"
    columns = math.ceil(math.sqrt(len(moments)))
    side = SHEET_PIXELS // columns - CAPTION_PIXELS
    replace_file(path, _jpg(_sheet(moments, columns, (side, side))))
    return share_sheet(folder, path)


def _frame_of_the_clip(at: Seconds, duration: Seconds, fps: float) -> int:
    last = max(0, math.ceil(duration * fps - 1e-3) - 1)
    return min(round(at * fps), last)


def picture_tokens(width: int, height: int) -> int:
    # Claude counts one token for each patch of 28 by 28 pixels:
    # platform.claude.com/docs/en/build-with-claude/vision
    return math.ceil(width / 28) * math.ceil(height / 28)


def large_sheet_tokens(file: File, count: int) -> int:
    assert file.video
    columns, (_, height) = _grid(count, file.video.width, file.video.height)
    return picture_tokens(SHEET_PIXELS, _sheet_height(count, columns, height))


def _sheet_height(cells: int, columns: int, cell_height: int) -> int:
    return math.ceil(cells / columns) * (CAPTION_PIXELS + cell_height)


class ClipStrip(NamedTuple):
    clip: str
    times: list[Seconds]


class StripSheet(NamedTuple):
    strips: list[ClipStrip]
    columns: int
    box: tuple[int, int]

    @property
    def tokens(self) -> int:
        stills = sum(len(strip.times) for strip in self.strips)
        height = _sheet_height(stills, self.columns, self.box[1])
        return picture_tokens(SHEET_PIXELS, height)


def _small_box(shapes: list[float], shorter_side: int) -> tuple[int, int]:
    shape = mode(shapes)
    longer = shorter_side * max(shape, 1 / shape)
    longer_side = min(round(longer / 2) * 2, SHEET_PIXELS - GAP_PIXELS)
    if shape >= 1:
        return longer_side, shorter_side
    return shorter_side, longer_side


def _filled_clip_by_clip(
    strips: list[ClipStrip], cells: int
) -> Iterator[list[ClipStrip]]:
    filled: list[ClipStrip] = []
    used = 0
    for strip in strips:
        if filled and used + len(strip.times) > cells:
            yield filled
            filled, used = [], 0
        filled.append(strip)
        used += len(strip.times)
    yield filled


def strip_layout(
    strips: list[ClipStrip], files: list[File], shorter_side: int
) -> list[StripSheet]:
    shapes = {
        file.clip: file.video.width / file.video.height for file in files if file.video
    }
    wide = [strip for strip in strips if shapes[strip.clip] >= 1]
    upright = [strip for strip in strips if shapes[strip.clip] < 1]
    layout = []
    for group in filter(None, (wide, upright)):
        box = _small_box([shapes[strip.clip] for strip in group], shorter_side)
        columns = max(1, SHEET_PIXELS // (box[0] + GAP_PIXELS))
        rows = max(1, SHEET_PIXELS // (box[1] + CAPTION_PIXELS))
        layout += [
            StripSheet(shown, columns, box)
            for shown in _filled_clip_by_clip(group, columns * rows)
        ]
    return layout


def _strip(
    folder: Folder, file: File, times: list[Seconds], box: tuple[int, int]
) -> list[Picture]:
    assert file.video
    proxy = ready_proxy(folder, file)
    fps = proxy_fps(folder, file)
    frames = [_frame_of_the_clip(at, file.video.duration, fps) for at in times]
    drawn_from = short_fingerprint([proxy.stem, frames, box])
    path = folder.state / "cache/sheets" / f"{file.id}-strip-{drawn_from}.jpg"
    width, height = box
    saved = None
    if path.is_file() and not path.is_symlink():
        saved = cv2.imread(str(path))
    if saved is None or saved.shape[:2] != (height, width * len(frames)):
        stills = [_thumbnail(proxy, _moment(frame, fps), box) for frame in frames]
        content = _jpg(np.hstack(stills))
        replace_file(path, content)
        # As a later run reads it, so that the sheets come out the same every time.
        saved = cv2.imdecode(np.frombuffer(content, np.uint8), cv2.IMREAD_COLOR)
        assert saved is not None
    return np.hsplit(saved.astype(np.uint8), len(frames))


class DrawnSheet(NamedTuple):
    file: str
    clips: list[str]


def _strip_if_readable(
    folder: Folder, file: File, times: list[Seconds], box: tuple[int, int]
) -> list[Picture] | ToolError:
    try:
        return _strip(folder, file, times, box)
    except ToolError as error:
        return error


def strip_sheets(folder: Folder, layout: list[StripSheet]) -> list[DrawnSheet]:
    files = {file.clip: file for file in clips(folder)}
    drawn: list[DrawnSheet] = []
    failed: list[ToolError] = []
    for sheet in layout:
        with ThreadPoolExecutor() as threads:
            drawing = [
                threads.submit(
                    copy_context().run,
                    _strip_if_readable,
                    folder,
                    files[strip.clip],
                    strip.times,
                    sheet.box,
                )
                for strip in sheet.strips
            ]
            pictures = [each.result() for each in drawing]
        readable = []
        for strip, stills in zip(sheet.strips, pictures, strict=True):
            if isinstance(stills, ToolError):
                failed.append(stills)
            else:
                readable.append((strip, stills))
        if not readable:
            continue
        cells = [
            (f"{strip.clip} {at:.1f}s", picture)
            for strip, stills in readable
            for at, picture in zip(strip.times, stills, strict=True)
        ]
        picture = _cells(cells, sheet.columns, sheet.box)
        # The hosted app never saves a sheet with this name, since it shows many clips:
        # folders.py there.
        name = f"all-clips-{len(drawn) + 1}.jpg"
        shown = [strip.clip for strip, _ in readable]
        drawn.append(DrawnSheet(write_sheet(folder, name, picture), shown))
    if failed and not drawn:
        raise failed[0]
    return drawn


def storyboard_sheet(
    folder: Folder, shots: list[tuple[str, Seconds, str]], path: Path
) -> Path:
    moments = []
    for clip, still, caption in shots:
        file = _clip_file(folder, clip)
        assert file.video
        proxy = ready_proxy(folder, file)
        fps = proxy_fps(folder, file)
        frame = _frame_of_the_clip(still, file.video.duration, fps)
        moments.append((proxy, _moment(frame, fps), caption))
    columns = max(3, math.ceil(math.sqrt(len(moments))))
    side = SHEET_PIXELS // columns - CAPTION_PIXELS
    replace_file(path, _jpg(_sheet(moments, columns, (side, side))))
    return share_sheet(folder, path)


def reference_sheet(
    folder: Folder,
    name: str,
    video: Path,
    size: tuple[int, int],
    shots: Sequence[ReferenceShot],
) -> tuple[list[str], int]:
    stills = [shots[n] for n in first_of_each_clip([shot.clip for shot in shots])]
    columns, box = _grid(min(len(stills), MAX_STILLS), *size)
    files = []
    for number, group in enumerate(batched(stills, MAX_STILLS), 1):
        cells = [
            (
                f"clip {shot.clip}  {shot.start:.2f}s",
                _thumbnail(video, (shot.start + shot.end) / 2, box),
            )
            for shot in group
        ]
        part = "" if number == 1 else f"-{number}"
        picture = _cells(cells, columns, box)
        files.append(write_sheet(folder, f"reference-{name}{part}.jpg", picture))
    return files, len(stills)


def motion_frames(length: Seconds, fps: float, every: Seconds) -> list[int]:
    last = max(round(length * fps) - 1, 0)
    wanted = stills_needed(0, last / fps, every)
    return evenly_drawn(0, last, min(wanted, MOTION_MOST_STILLS))


def decoded_stills(
    path: Path, video: Video, frames: Sequence[int], box: tuple[int, int]
) -> list[Picture]:
    width, height = box
    wanted = one_of_the_frames(frames)
    raw = run_tool(
        "ffmpeg",
        "-i",
        path,
        *("-map", "0:V:0"),
        *("-vf", f"select='{wanted}',scale={width}:{height}:flags=area"),
        *("-fps_mode", "passthrough", "-frames:v", str(len(frames))),
        *("-pix_fmt", "bgr24", "-f", "rawvideo"),
        timeout=TIMEOUT_BASE_SECONDS + TIMEOUT_SECONDS_PER_SECOND * video.duration,
    )
    return list(np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3))


def motion_grid(width: int, height: int, most: int) -> tuple[int, int, tuple[int, int]]:
    for per_sheet in range(most, 0, -1):
        cell, columns = max(
            (_widest_cell(columns, per_sheet, width / height), columns)
            for columns in range(1, per_sheet + 1)
        )
        if cell >= MOTION_NARROWEST_CELL:
            break
    return per_sheet, columns, (cell, max(1, round(cell * height / width)))


def _widest_cell(columns: int, count: int, aspect: float) -> int:
    rows = math.ceil(count / columns)
    by_width = MOTION_SHEET_PIXELS // columns - GAP_PIXELS
    by_height = (MOTION_SHEET_PIXELS // rows - CAPTION_PIXELS) * aspect
    return max(1, math.floor(min(by_width, by_height, MOTION_WIDEST_CELL)))


def motion_pictures(
    path: Path, video: Video, frames: Sequence[int], most: int, counted_from: int = 0
) -> list[Picture]:
    per_sheet, columns, box = motion_grid(video.width, video.height, most)
    stills = decoded_stills(path, video, frames, box)
    cells = [
        (f"{(frame - counted_from) / video.fps:.2f}s", still)
        for frame, still in zip(frames, stills, strict=False)
    ]
    sheet_width = columns * (box[0] + GAP_PIXELS)
    return [
        _cells(list(group), columns, box, sheet_width=sheet_width)
        for group in batched(cells, per_sheet)
    ]


def motion_sheets(
    folder: Folder,
    name: str,
    path: Path,
    video: Video,
    length: Seconds,
    every: Seconds,
) -> tuple[list[str], Seconds]:
    frames = motion_frames(length, video.fps, every)
    pictures = motion_pictures(path, video, frames, MOTION_STILLS_ON_A_SHEET)
    files = [
        write_sheet(folder, f"reference-{name}-motion-{number}.jpg", picture)
        for number, picture in enumerate(pictures, 1)
    ]
    apart = frames[-1] / video.fps / max(len(frames) - 1, 1)
    return files, round(apart, 3)


def part_sheet(path: Path, video: Video, first: int, last: int, stills: int) -> bytes:
    frames = evenly_drawn(first, last, stills)
    [picture] = motion_pictures(path, video, frames, stills, counted_from=first)
    return _jpg(picture)


CUTOUT_FRAMES = 8
CUTOUT_CHANGES = 2
CUTOUT_COLUMNS = 4
CUTOUT_LONGEST_SIDE = 2
MAGENTA = (255, 0, 255)
OUTLINE_YELLOW = (0, 255, 255)


def frames_to_show(mattes: Iterable[Matte]) -> list[int]:
    areas = [int(np.count_nonzero(matte)) for matte in mattes]
    wanted = {0, len(areas) - 1}
    for first in [*_biggest_area_changes(areas), *_longest_empty_edge(areas)]:
        wanted |= {first, first + 1}
    return _spread(sorted(wanted), min(CUTOUT_FRAMES, len(areas)))


def _biggest_area_changes(areas: list[int]) -> list[int]:
    changes = [
        (abs(after - before) / max(before, after), number)
        for number, (before, after) in enumerate(pairwise(areas))
        if before and after and before != after
    ]
    changes.sort(key=lambda change: (-change[0], change[1]))
    return [number for _, number in changes[:CUTOUT_CHANGES]]


def _longest_empty_edge(areas: list[int]) -> list[int]:
    runs = [
        list(run)
        for empty, run in groupby(range(len(areas)), lambda n: not areas[n])
        if empty
    ]
    if not runs:
        return []
    longest = max(runs, key=len)
    if longest[0]:
        return [longest[0] - 1]
    return [longest[-1]] if longest[-1] + 1 < len(areas) else []


def _spread(wanted: list[int], total: int) -> list[int]:
    gaps = list(pairwise(wanted))
    parts = [1] * len(gaps)
    for _ in range(total - len(wanted)):
        widest = max(
            range(len(gaps)), key=lambda n: (gaps[n][1] - gaps[n][0]) / parts[n]
        )
        parts[widest] += 1
    between = {
        round(float(frame))
        for (first, last), count in zip(gaps, parts, strict=True)
        for frame in np.linspace(first, last, count + 1)
    }
    return sorted(between | set(wanted))


def crop_size(boxes: Iterable[Box], width: int, height: int) -> tuple[int, int]:
    wide, high = (max(sides) for sides in zip(*(box[2:] for box in boxes), strict=True))
    across, down = _doubled(wide, width), _doubled(high, height)
    across = max(across, min(down // CUTOUT_LONGEST_SIDE, width))
    down = max(down, min(across // CUTOUT_LONGEST_SIDE, height))
    return across, down


def _doubled(share: float, pixels: int) -> int:
    return min(pixels, math.ceil(2 * share * pixels - 1e-6))


def crop_around(box: Box, size: tuple[int, int], width: int, height: int) -> Crop:
    left, top, wide, high = box
    start_x = _centred(left + wide / 2, size[0], width)
    start_y = _centred(top + high / 2, size[1], height)
    return start_x, start_y, start_x + size[0], start_y + size[1]


def _centred(middle: float, length: int, limit: int) -> int:
    return min(max(0, round(middle * limit - length / 2)), limit - length)


def nearest_box(boxes: Mapping[int, Box], number: int) -> Box:
    return boxes[min(boxes, key=lambda found: abs(found - number))]


def cutout_sheet(folder: Folder, report: CutoutsReport) -> Path:
    saved = load_saved(folder.root / report.path)
    proxy = ready_proxy(folder, _clip_file(folder, report.clip))
    height, width = saved.shape
    shown = frames_to_show(saved.matte(n) > 0 for n in range(len(saved.present)))
    mattes = (saved.matte(number) > 0 for number in range(len(saved.present)))
    boxes = {
        number: exact_box(matte) for number, matte in enumerate(mattes) if matte.any()
    }
    size = crop_size(boxes.values(), width, height)
    columns, pane = _pane_grid(len(shown), size)
    cells = []
    for place, number in enumerate(shown, 1):
        frame = round(saved.start * saved.fps) + number
        picture = first_frame(
            proxy,
            _moment(frame, saved.fps),
            ["-vf", f"scale={width}:{height}:flags=area"],
            (width, height),
        )
        empty = "" if saved.present[number] else "  empty"
        caption = f"{place}  {saved.start + number / saved.fps:.2f}s{empty}"
        crop = crop_around(nearest_box(boxes, number), size, width, height)
        cells.append((caption, _pair(picture, saved.matte(number), crop, pane)))
    path = folder.artifacts / "sheets" / f"cutouts-{Path(report.path).stem}.jpg"
    box = (2 * pane[0] + GAP_PIXELS, pane[1])
    replace_file(path, _jpg(_cells(cells, columns, box)))
    return share_sheet(folder, path)


def _pane_grid(count: int, size: tuple[int, int]) -> tuple[int, tuple[int, int]]:
    shape = size[1] / size[0]

    def pane_width(columns: int) -> int:
        return (SHEET_PIXELS // columns - 2 * GAP_PIXELS) // 2

    def seen_width(columns: int) -> float:
        rows = math.ceil(count / columns)
        height = rows * (CAPTION_PIXELS + pane_width(columns) * shape)
        return pane_width(columns) * min(1, SHEET_PIXELS / height)

    columns = max(range(1, CUTOUT_COLUMNS + 1), key=seen_width)
    wide = pane_width(columns)
    return columns, (wide, max(1, round(wide * shape)))


def _pair(
    picture: Picture,
    matte: NDArray[np.uint8],
    crop: Crop,
    pane: tuple[int, int],
) -> Picture:
    left, top, right, bottom = crop
    shown = cv2.resize(
        picture[top:bottom, left:right], pane, interpolation=cv2.INTER_CUBIC
    )
    inside = cv2.resize(matte[top:bottom, left:right], pane) > HALF
    outlines, _ = cv2.findContours(
        inside.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE
    )
    outlined = shown.copy()
    cv2.drawContours(outlined, outlines, -1, OUTLINE_YELLOW, 2)
    cut = np.where(inside[..., None], shown, np.array(MAGENTA, np.uint8))
    return _side_by_side(outlined, cut)


def _side_by_side(
    left: NDArray[Any], right: NDArray[Any], gap_level: int = 0
) -> Picture:
    gap = np.full((left.shape[0], GAP_PIXELS, 3), gap_level, np.uint8)
    return np.hstack([left, gap, right]).astype(np.uint8)


def _clip_file(folder: Folder, clip: str) -> File:
    files = {file.clip: file for file in clips(folder)}
    if clip not in files:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(files)}")
    return files[clip]


def _grid(count: int, width: int, height: int) -> tuple[int, tuple[int, int]]:
    columns = max(min(3, count), math.ceil(math.sqrt(count * height / width)))
    cell = SHEET_PIXELS // columns - GAP_PIXELS
    return columns, (cell, round(cell * height / width))


def _moment(frame: float, fps: float) -> float:
    # Half a frame early, so that rounding doesn't skip to the next one.
    return max(0, (frame - 0.5) / fps)


class GradeSheet(State):
    file: str
    warnings: list[str]


def grade_sheet(folder: Folder) -> GradeSheet:
    cut = load_revision(folder)
    name = f"grade-{cut.alternative}-{cut.revision}.jpg"
    path = folder.artifacts / "sheets" / name
    if path.exists() and not any(clip.zones for clip in cut.clips):
        return GradeSheet(file=str(share_sheet(folder, path)), warnings=[])
    names = [f"Clip {number}" for number in range(1, len(cut.clips) + 1)]
    [planned, *_] = planned_sizes(folder, final=False)
    drawable, warnings = without_missing_cut_outs(folder, cut, planned, names)
    return GradeSheet(
        file=write_sheet(folder, name, _graded_cells(folder, drawable, planned)),
        warnings=warnings,
    )


def write_sheet(folder: Folder, name: str, picture: Picture) -> str:
    path = folder.artifacts / "sheets" / name
    replace_file(path, _jpg(picture))
    return str(share_sheet(folder, path))


def without_missing_cut_outs(
    folder: Folder, cut: Revision, planned: PlannedSize, names: Sequence[str]
) -> tuple[Revision, list[str]]:
    files = {file.id: file for file in clips(folder)}
    fps = presets(folder).formats[planned.format].fps
    drawable, warnings = [], []
    for number, name in enumerate(names, 1):
        clip, file = clip_and_file(cut.clips, files, number)
        filmed = Filmed.of(folder, file, clip)
        if refusals := missing_cut_outs(filmed, clip.zones, fps):
            warnings += [f"{name}: {refusal}" for refusal in refusals]
            kept = [zone for zone in clip.zones if not zone.object]
            clip = clip.model_copy(update={"zones": kept})
        drawable.append(clip)
    return cut.model_copy(update={"clips": drawable}), warnings


def _graded_cells(folder: Folder, cut: Revision, planned: PlannedSize) -> Picture:
    numbers = [str(number) for number in range(1, len(cut.clips) + 1)]
    columns = min(GRADE_COLUMNS, len(cut.clips))
    return graded_cells(folder, cut, planned, numbers, columns)


def graded_cells(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    labels: Sequence[str],
    columns: int,
    rows: Sequence[str] = ("before", "after"),
) -> Picture:
    files = {file.id: file for file in clips(folder)}
    width = SHEET_PIXELS // columns - GAP_PIXELS
    size = width, round(width * planned.height / planned.width / 2) * 2
    plain = ungraded_reel(cut).model_copy(
        update={"clips": [ungraded(clip) for clip in cut.clips]}
    )
    versions = {"before": plain, "after": cut}
    blank = "", np.zeros((size[1], size[0], 3), np.uint8)
    cells: list[tuple[str, Picture]] = []
    for first in range(0, len(cut.clips), columns):
        for row in rows:
            shown = versions[row]
            pictures = [
                (
                    f"{label} {row}",
                    clip_frame(folder, shown, planned, clip, files[clip.file], size),
                )
                for label, clip in zip(
                    labels[first : first + columns],
                    shown.clips[first : first + columns],
                    strict=True,
                )
            ]
            cells += [*pictures, *[blank] * (columns - len(pictures))]
    return _cells(cells, columns, size)


def side_by_side(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    label: str,
    time: Seconds | None = None,
) -> Picture:
    [clip] = cut.clips
    [file] = [each for each in clips(folder) if each.id == clip.file]
    width = SHEET_PIXELS // 2 - GAP_PIXELS
    size = width, round(width * planned.height / planned.width / 2) * 2
    versions = {
        "before": (ungraded_reel(cut), ungraded(clip)),
        "after": (cut, clip),
    }
    cells = [
        (f"{label} {name}", clip_frame(folder, shown, planned, of, file, size, time))
        for name, (shown, of) in versions.items()
    ]
    return _cells(cells, 2, size)


def graded_moments(
    folder: Folder, cut: Revision, planned: PlannedSize, times: Sequence[Seconds]
) -> Picture:
    [clip] = cut.clips
    [file] = [each for each in clips(folder) if each.id == clip.file]
    columns, box = _grid(len(times), planned.width, planned.height)
    size = box[0] // 2 * 2, box[1] // 2 * 2
    cells = [
        (f"{time:.2f}s", clip_frame(folder, cut, planned, clip, file, size, time))
        for time in times
    ]
    return _cells(cells, columns, size)


def ungraded(clip: Clip) -> Clip:
    return clip.model_copy(update={"grade": Grade(), "zones": []})


class ZoneSeen(State):
    zone: int
    name: str
    cover: float
    lost: float | None
    amounts: list[float] = Field(
        default_factory=list, exclude_if=lambda amounts: not amounts
    )


class ClipGradeSheet(State):
    file: str
    times: list[Seconds]
    zones: list[ZoneSeen]


def clip_grade_sheet(folder: Folder, number: int, count: int) -> ClipGradeSheet:
    cut = load_revision(folder)
    [planned, *_] = planned_sizes(folder, final=False)
    name = f"grade-{cut.alternative}-{cut.revision}-clip{number}-{count}.jpg"
    return clip_sheet(folder, cut, planned, number, name, count, columns=count)


def clip_sheet(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    number: int,
    name: str,
    count: int,
    columns: int,
) -> ClipGradeSheet:
    files = {file.id: file for file in clips(folder)}
    clip, file = clip_and_file(cut.clips, files, number)
    assert file.video
    width = SHEET_PIXELS // columns - GAP_PIXELS
    size = width, round(width * planned.height / planned.width / 2) * 2
    times = times_across(clip, begin(clip.in_, file.video), count)
    plain = ungraded_reel(cut)

    def row(label: str, shown: Revision, of: Clip) -> list[tuple[str, Picture]]:
        return [
            (
                f"{label} {time:.2f}s",
                clip_frame(folder, shown, planned, of, file, size, time),
            )
            for time in times
        ]

    cells = row("before", plain, ungraded(clip))
    seen = []
    filmed = Filmed.of(folder, file, clip)
    for place, zone in enumerate(clip.zones, 1):
        upto = clip.model_copy(update={"zones": clip.zones[:place]})
        masks = [_mask(folder, plain, planned, upto, file, size, t) for t in times]
        label = zone.name or f"zone {place}"
        amounts = []
        if zone.amount != 1:
            amounts = [round(zone.amount_at(time), 2) for time in times]
        on = [f" {amount:.0%}" for amount in amounts] or [""] * len(times)
        cells += [
            (f"{label} {time:.2f}s{share}", mask.framed)
            for time, mask, share in zip(times, masks, on, strict=True)
        ]
        cover = sum(mask.cover for mask in masks) / len(masks)
        seen.append(
            ZoneSeen(
                zone=place,
                name=zone.name,
                cover=round(cover, 3),
                lost=lost_share(filmed, zone),
                amounts=amounts,
            )
        )
    cells += row("after", cut, clip)
    made = write_sheet(folder, name, _cells(cells, columns, size))
    return ClipGradeSheet(file=made, times=times, zones=seen)


def times_across(clip: Clip, start: Seconds, count: int) -> list[Seconds]:
    reel = [(number + 0.5) * clip.length / count for number in range(count)]
    if clip.freeze:
        found = [start for _ in reel]
    elif clip.reverse:
        end = start + clip.out - clip.in_
        found = [end - timing.clip_time(clip.speed, time) for time in reel]
    else:
        found = [start + timing.clip_time(clip.speed, time) for time in reel]
    return [rounded(max(0.0, time)) for time in found]


def ungraded_reel(cut: Revision) -> Revision:
    look = cut.settings.look.model_copy(update={"preset": None})
    settings = cut.settings.model_copy(update={"look": look, "grade": Grade()})
    return cut.model_copy(update={"settings": settings})


def _with_neutral_zones(clip: Clip) -> Clip:
    zones = [zone.model_copy(update=CHANGES_NOTHING) for zone in clip.zones]
    return clip.model_copy(update={"grade": Grade(), "zones": zones})


def _without_grade_and_zones(inset: Inset) -> Inset:
    return inset.model_copy(update={"grade": Grade(), "zones": []})


def _without_grades_and_effects(cut: Revision, removed: Collection[str]) -> Revision:
    plain = ungraded_reel(cut)
    return plain.model_copy(
        update={
            "clips": [_with_neutral_zones(clip) for clip in cut.clips],
            "insets": [_without_grade_and_zones(inset) for inset in cut.insets],
            "effects": [use for use in cut.effects if use.effect not in removed],
        }
    )


class ShotMiddles(NamedTuple):
    counts: list[int]
    borders: list[int]
    frames: list[int]


def _shot_middles(cut: Revision, fps: float) -> ShotMiddles:
    counts, borders = shot_frames(cut.clips, fps)
    middles = [
        first + count // 2 for first, count in zip(borders, counts, strict=False)
    ]
    return ShotMiddles(counts, borders, middles)


def _ungraded_frames(
    folder: Folder,
    cut: Revision,
    removed: Collection[str],
    size: PlannedSize,
    frames: list[int],
    holder: str,
) -> dict[int, Still]:
    step = render_step(folder, final=False)
    with cancellable(step.stamps), render_lock(folder, step, holder):
        return reel_frames(
            folder, _without_grades_and_effects(cut, removed), size.format, frames
        )


MEASURING_HOLDS_THE_RENDER_LOCK = (
    "pmag is measuring the light of the draft. Fix: try again in a moment"
)


def brightness(folder: Folder, cut: Revision, draft: Path) -> Brightness:
    size, fps = _draft_format(folder)
    counts, _, middles = _shot_middles(cut, fps)
    plain = _ungraded_frames(
        folder, cut, GRADING_EFFECTS, size, middles, MEASURING_HOLDS_THE_RENDER_LOCK
    )
    return Brightness(
        ungraded=_average_light([plain[frame] for frame in middles], fps, counts),
        draft=_average_light([Still(draft, frame) for frame in middles], fps, counts),
    )


class LookPair(State):
    shot: int
    start: Seconds
    end: Seconds
    at: Seconds
    without: str
    drawn_with: str = Field(serialization_alias="with")


class LookPairs(State):
    shots: list[LookPair]
    warnings: list[str]


LOOK_PAIRS_HOLD_THE_RENDER_LOCK = (
    "pmag look-pairs is drawing the edit without its look. Fix: try again in a moment"
)
NO_DRAFT_OF_THE_EDIT = "There is no draft of the current edit. Fix: pmag draft"


def look_pairs(
    folder: Folder,
    side: int | None,
    head: Head | None = None,
    shot: int | None = None,
    format_: str | None = None,
    *,
    for_page: bool = False,
) -> LookPairs:
    cut = load_revision(folder, head)
    if shot is not None and not 1 <= shot <= len(cut.clips):
        raise UserError(f"There is no shot {shot}. Fix: choose 1 to {len(cut.clips)}")
    size, fps = _draft_format(folder, cut, format_)
    if head:
        draft = _draft_of_revision(folder, head, size.format)
    else:
        draft = _current_draft(folder, cut, size.format)
    _, borders, middles = _shot_middles(cut, fps)
    numbers = range(1, len(cut.clips) + 1) if shot is None else [shot]
    wanted = [middles[number - 1] for number in numbers]
    holder = PAGE_DRAWS if for_page else LOOK_PAIRS_HOLD_THE_RENDER_LOCK
    plain = _ungraded_frames(folder, cut, LOOK_EFFECTS, size, wanted, holder)
    box = _within_side(size, side or folder_settings(folder).checks.look_side)
    stem = f"look-{cut.alternative}-{cut.revision}"
    if format_:
        stem += f"-{format_}"
    names = [
        f"{stem}-shot{number}-{half}.jpg"
        for half in ("without", "with")
        for number in numbers
    ]
    stills = [plain[frame] for frame in wanted]
    stills += [Still(draft, frame) for frame in wanted]
    written = _write_frames(folder, names, stills, fps, box)
    without, drawn_with = written[: len(numbers)], written[len(numbers) :]
    pairs = [
        LookPair(
            shot=number,
            start=round(borders[number - 1] / fps, 3),
            end=round(borders[number] / fps, 3),
            at=round(middle / fps, 3),
            without=plain_picture,
            drawn_with=drawn_picture,
        )
        for number, middle, plain_picture, drawn_picture in zip(
            numbers, wanted, without, drawn_with, strict=True
        )
    ]
    return LookPairs(shots=pairs, warnings=[])


def _current_draft(folder: Folder, cut: Revision, name: str) -> Path:
    made_from = fingerprint(render_inputs(folder, cut))
    for video, made in rendered(folder, made_from).items():
        if made.current and not made.final and made.format == name:
            return video
    raise UserError(NO_DRAFT_OF_THE_EDIT)


def _draft_of(folder: Folder, head: Head, format_: str) -> Path | None:
    wanted = (head.revision, head.alternative, format_, False)
    return next(
        (
            path
            for path, made in rendered(folder, None).items()
            if (made.revision, made.alternative, made.format, made.final) == wanted
        ),
        None,
    )


def _draft_of_revision(folder: Folder, head: Head, format_: str) -> Path:
    if video := _draft_of(folder, head, format_):
        return video
    raise UserError(
        f"There is no draft of revision {head.revision}{head.alternative} in "
        f"{format_}. Fix: pmag edit restore {head.revision} "
        f"--alternative {head.alternative}, then pmag draft"
    )


def _within_side(size: PlannedSize, longest: int) -> tuple[int, int]:
    scale = min(1, longest / max(size.width, size.height))
    return round(size.width * scale), round(size.height * scale)


def _write_frames(
    folder: Folder,
    names: list[str],
    stills: list[Still],
    fps: float,
    box: tuple[int, int],
) -> list[str]:
    scaled = ["-vf", f"scale={box[0]}:{box[1]}:flags=area"]

    def written(name: str, still: Still) -> str:
        picture = first_frame(still.video, _moment(still.frame, fps), scaled, box)
        return write_sheet(folder, name, picture)

    with ThreadPoolExecutor() as threads:
        return [*threads.map(written, names, stills)]


def _average_light(stills: list[Still], fps: float, weights: list[int]) -> float:
    box = LIGHT_SAMPLE_PIXELS, LIGHT_SAMPLE_PIXELS
    small = ["-vf", f"scale={box[0]}:{box[1]}:flags=area"]

    def light(still: Still) -> float:
        picture = first_frame(still.video, _moment(still.frame, fps), small, box)
        return measure_tone(picture[..., ::-1]).light

    with ThreadPoolExecutor() as threads:
        return float(np.average([*threads.map(light, stills)], weights=weights))


class MaskCell(NamedTuple):
    framed: Picture
    cover: float


def _mask(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    clip: Clip,
    file: File,
    size: tuple[int, int],
    time: Seconds,
) -> MaskCell:
    assert file.video
    width, height = size
    crop = clip.crops.get(planned.format)
    part = view(file.video, width / height, clip.subject, crop, planned.mode)
    room = surround_for(crop, planned.mode, cut.settings.framing).room(size)
    wide, high = inner_size(file, part, room)
    options = frame_options(
        folder, cut, planned, clip, file, (wide, high), time, show_mask=True
    )
    mask = first_frame(ready_proxy(folder, file), time, options, (wide, high))
    framed = np.zeros((height, width, 3), np.uint8)
    left, top = (width - wide) // 2, (height - high) // 2
    framed[top : top + high, left : left + wide] = mask
    return MaskCell(framed, float(mask.mean()) / 255)


def clip_frame(
    folder: Folder,
    cut: Revision,
    planned: PlannedSize,
    clip: Clip,
    file: File,
    size: tuple[int, int],
    time: Seconds | None = None,
) -> Picture:
    assert file.video
    time = begin(sum(footage_span(clip)) / 2, file.video) if time is None else time
    options = frame_options(folder, cut, planned, clip, file, size, time)
    return first_frame(ready_proxy(folder, file), time, options, size)


def labelled_sheet(cells: list[tuple[str, Picture]], box: tuple[int, int]) -> bytes:
    columns, fitted = _grid(len(cells), *box)
    return _jpg(
        _cells(
            [(caption, _padded(picture, fitted)) for caption, picture in cells],
            columns,
            fitted,
        )
    )


def _padded(picture: Picture, size: tuple[int, int]) -> Picture:
    width, height = size
    tall, wide = picture.shape[:2]
    scale = min(width / wide, height / tall)
    across = min(width, max(1, round(wide * scale)))
    down = min(height, max(1, round(tall * scale)))
    left, top = (width - across) // 2, (height - down) // 2
    padded = np.zeros((height, width, 3), np.uint8)
    padded[top : top + down, left : left + across] = cv2.resize(picture, (across, down))
    return padded


def stills_sheet(video: Path, size: tuple[int, int], times: list[float]) -> bytes:
    columns, box = _grid(len(times), *size)
    return _jpg(_sheet([(video, time, f"{time:.2f}s") for time in times], columns, box))


def _jpg(picture: Picture) -> bytes:
    """Only the pixels, so that no location goes with them."""
    return cv2.imencode(".jpg", picture)[1].tobytes()


def _sheet(
    moments: list[tuple[Path, float, str]],
    columns: int,
    box: tuple[int, int],
    sheet_width: int = SHEET_PIXELS,
) -> Picture:
    captions = [f"{place}  {caption}" for place, (*_, caption) in enumerate(moments, 1)]
    return _cells(
        list(zip(captions, _thumbnails(moments, box), strict=True)),
        columns,
        box,
        sheet_width=sheet_width,
    )


def _thumbnails(
    moments: list[tuple[Path, float, str]], box: tuple[int, int]
) -> list[Picture]:
    with ThreadPoolExecutor() as threads:
        drawing = [
            threads.submit(copy_context().run, _thumbnail, video, time, box)
            for video, time, _ in moments
        ]
        return [each.result() for each in drawing]


def _cells(
    cells: list[tuple[str, Picture]],
    columns: int,
    box: tuple[int, int],
    background: int = 0,
    sheet_width: int = SHEET_PIXELS,
) -> Picture:
    width, height = box
    cell = sheet_width // columns
    tall = _sheet_height(len(cells), columns, height)
    sheet = np.full((tall, sheet_width, 3), background, np.uint8)
    for place, (caption, picture) in enumerate(cells):
        row, column = divmod(place, columns)
        y, x = row * (CAPTION_PIXELS + height), column * cell
        cv2.putText(
            sheet,
            caption,
            (x + 4, y + CAPTION_PIXELS - 5),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
        sheet[y + CAPTION_PIXELS : y + CAPTION_PIXELS + height, x : x + width] = picture
    return sheet


def _thumbnail(video: Path, time: float, size: tuple[int, int]) -> Picture:
    width, height = size
    # `force_original_aspect_ratio=decrease` makes a side of a very thin picture 0 pixels,
    # which ffmpeg refuses.
    smaller = f"min({width}/iw,{height}/ih)"
    fit = f"scale=w='max(1,round(iw*{smaller}))':h='max(1,round(ih*{smaller}))'"
    fit += f",pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    return first_frame(video, time, ["-vf", fit], size)


def first_frame(
    video: Path,
    time: float,
    options: list[str],
    size: tuple[int, int],
    pix_fmt: str = "bgr24",
) -> Picture:
    width, height = size
    show = [*options, "-frames:v", "1", "-pix_fmt", pix_fmt, "-f", "rawvideo"]
    raw = run_tool("ffmpeg", "-ss", f"{time:.6f}", "-i", video, *show)
    if not raw:
        last = max(0, max(picture_times(video), default=0) - ROUNDING_SECONDS)
        raw = run_tool("ffmpeg", "-ss", f"{last:.6f}", "-i", video, *show)
    if not raw:
        raise ToolError(f"ffmpeg found no picture in {video.name}")
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)
