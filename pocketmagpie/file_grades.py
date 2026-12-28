import json
import math
import os
import shutil
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Sequence
from datetime import UTC
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any, Literal, NamedTuple

import cv2
import numpy as np
from pydantic import Field, ValidationError

from pocketmagpie import colour, health, scopes, shape_follow, sheets, zones
from pocketmagpie.assemble import Clip, Revision
from pocketmagpie.colour import Grade
from pocketmagpie.compose import OUT, prepare
from pocketmagpie.cutouts import cutout_inputs
from pocketmagpie.edit import wrong_fields
from pocketmagpie.held_pictures import picture_times
from pocketmagpie.machines import cancellable, job
from pocketmagpie.presets import Presets, decoder, h264, presets
from pocketmagpie.project import Look, ProjectSettings
from pocketmagpie.proxies import BT709_LIMITED, clips, turn_filter
from pocketmagpie.render import (
    PlannedSize,
    clip_grading,
    places_of_shot,
    with_long_filters_in_files,
)
from pocketmagpie.scan import File, Video, library, original
from pocketmagpie.sound.tracks import best_track, probe_sound
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    Step,
    UserError,
    and_joined,
    fingerprint,
    folder_settings,
    frame_at,
    in_words,
    locked,
    refuse_links,
    refuse_own_link,
    refuse_unknown_clip,
    short_fingerprint,
)
from pocketmagpie.timing import PAST_HALFWAY_SECONDS, Playback
from pocketmagpie.tools import (
    frame_rate,
    main_picture,
    required_tools,
    run_tool,
    still_filters,
    upright_still_input,
)
from pocketmagpie.zones import Zones, late_problem

GRADED_COPY_VERSION = 1
PLACE = PurePosixPath("Exports/Graded")
ROWS_ON_A_SHEET = 6
MOST_COLUMNS_FOR_A_PHOTO = 3
WHOLE = 0.0, 0.0, 1.0, 1.0
EXACT_SCALING = "lanczos+accurate_rnd+full_chroma_int"
ESTIMATED_JPEG_BYTES_PER_PIXEL = 0.5
# A variable-rate file's average is below the rate of its bursts, whose frames a copy
# at the average would drop. Far above 240, the stated rate is only a time base.
NOMINAL_RATE_MARGIN = 1.01
HIGHEST_NOMINAL_RATE = 240
# Most screens show 60 pictures a second. From that rate on, a copy plays there like one
# at the nominal rate. Below it, pictures off their filmed time stutter: 24 pictures a
# second fit into 40 without a loss, but shown for one frame and two in turn.
SCREEN_FPS = 60
MOST_SECONDS_OFF = 0.25 / SCREEN_FPS
MOST_AAC_CHANNELS = 8

CopyState = Literal["none", "current", "old", "not_ours"]


class FileGrade(State):
    grade: Grade = Field(default_factory=Grade)
    zones: Zones = Field(default_factory=list)


class FileGrades(State):
    files: dict[str, FileGrade] = Field(default_factory=dict)


class Stamp(State):
    made_from: str
    size: int
    mtime_ns: int


class WrittenCopy(Stamp):
    file: str
    previous: Stamp | None = None


class WrittenCopies(State):
    copies: dict[str, WrittenCopy] = Field(default_factory=dict)


class Changed(State):
    set: list[str]
    forgotten: list[str]
    undecided: list[str]


class Listed(State):
    clip: str
    path: str
    kind: str
    width: int
    height: int
    seconds: float | None
    grade: dict[str, Any] | None
    zones: list[dict[str, Any]]
    decided: bool
    copy_state: CopyState = Field(alias="copy")


class Listing(State):
    files: list[Listed]
    undecided: list[str]
    unreadable: list[str]


class Sheets(State):
    files: list[str]
    warnings: list[str]


class ClipSheet(Sheets):
    times: list[float]
    zones: list[sheets.ZoneSeen]


class LeftOut(State):
    current: list[str] = Field(default_factory=list)
    undecided: list[str] = Field(default_factory=list)
    not_ours: dict[str, str] = Field(default_factory=dict)
    failed: dict[str, str] = Field(default_factory=dict)


class Exported(LeftOut):
    made: dict[str, str]
    place: str


class ExportPlan(LeftOut):
    to_make: list[str]
    video_seconds: float
    estimated_mb: float
    place: str


def _grades_path(folder: Folder) -> Path:
    return folder.state / "file-grades.json"


def _copies_path(folder: Folder) -> Path:
    return folder.state / "graded-copies.json"


def load_grades(folder: Folder) -> FileGrades:
    path = _grades_path(folder)
    return FileGrades.load(path) if path.exists() else FileGrades()


def _load_written_copies(folder: Folder) -> WrittenCopies:
    path = _copies_path(folder)
    return WrittenCopies.load(path) if path.exists() else WrittenCopies()


def _files(folder: Folder) -> dict[str, File]:
    found = {str(file.clip): file for file in clips(folder)}
    if not found:
        raise UserError("There are no photos or videos. Fix: pmag scan")
    return found


def _chosen(files: dict[str, File], names: Sequence[str]) -> list[str]:
    for name in names:
        refuse_unknown_clip(name, files)
    return [name for name in files if not names or name in names]


def set_grades(folder: Folder, text: str) -> Changed:
    files = _files(folder)
    entries = _parsed(text, files)
    with locked(folder.state / "stamps/file-grades.lock"):
        grades = load_grades(folder)
        for name, entry in entries.items():
            if entry is None:
                grades.files.pop(name, None)
            else:
                grades.files[name] = entry
        grades.save(_grades_path(folder))
    return Changed(
        set=[name for name, entry in entries.items() if entry is not None],
        forgotten=[name for name, entry in entries.items() if entry is None],
        undecided=[name for name in files if name not in grades.files],
    )


def _parsed(text: str, files: dict[str, File]) -> dict[str, FileGrade | None]:
    shape = 'Fix: give {"c001": {"grade": {...}, "zones": [...]}}, see --help'
    try:
        given = json.loads(text)
    except json.JSONDecodeError as error:
        raise UserError(f"That isn't JSON: {error}. {shape}") from None
    if not isinstance(given, dict):
        raise UserError(f"That isn't an object of clips. {shape}")
    found: dict[str, FileGrade | None] = {}
    problems = []
    for name, value in given.items():
        if name not in files:
            problems.append(f"{name}: isn't a clip")
            continue
        if value is None:
            found[name] = None
            continue
        try:
            entry = FileGrade.model_validate(value)
        except ValidationError as error:
            problems += wrong_fields(error, [name])
            continue
        video = files[name].video
        assert video
        photo = files[name].kind == "photo"
        if late := late_problem(entry.zones, video.duration, photo):
            problems.append(f"{name}: {late}")
        found[name] = entry
    if problems:
        said = "\n".join(problems)
        raise UserError(
            f"{said}\nNothing was changed. Fix: correct these and give all again, "
            "with clip names from pmag grades list"
        )
    return found


def listing(folder: Folder, names: Sequence[str] = ()) -> Listing:
    files = _files(folder)
    grades, written = load_grades(folder), _load_written_copies(folder)
    found = presets(folder)
    paths = copy_paths(folder, files, written)
    listed = []
    for name in _chosen(files, names):
        file, entry = files[name], grades.files.get(name)
        assert file.video
        made_from = _made_from_or_none(folder, found, file, entry)
        listed.append(
            Listed(
                clip=name,
                path=file.path,
                kind=file.kind,
                width=file.video.width,
                height=file.video.height,
                seconds=None if file.kind == "photo" else file.video.duration,
                grade=entry.grade.model_dump(exclude_defaults=True) if entry else None,
                zones=[
                    z.model_dump(mode="json", exclude_defaults=True)
                    for z in entry.zones
                ]
                if entry
                else [],
                decided=entry is not None,
                copy=_copy_state(folder, written, paths[name], made_from),
            )
        )
    return Listing(
        files=listed,
        undecided=[name for name in files if name not in grades.files],
        unreadable=sorted(
            file.path
            for file in library(folder).files
            if file.kind != "audio" and not file.video and not file.missing
        ),
    )


def _made_from_or_none(
    folder: Folder, found: Presets, file: File, entry: FileGrade | None
) -> str | None:
    if entry is None:
        return None
    try:
        return _made_from(folder, found, file, entry)
    except UserError:
        return None


def _planned(folder: Folder) -> PlannedSize:
    return PlannedSize(
        format=presets(folder).defaults.formats[0],
        width=sheets.SHEET_PIXELS,
        height=sheets.SHEET_PIXELS,
        mode="fit",
        upscale=None,
    )


def _whole_file(number: int, name: str, file: File, entry: FileGrade) -> Clip:
    assert file.video
    return Clip.model_validate(
        {
            "slot": number,
            "shot": name,
            "file": file.id,
            "in": 0,
            "out": file.video.duration,
            "freeze": file.kind == "photo",
            "why": "the whole file",
            "grade": entry.grade,
            "zones": entry.zones,
        }
    )


def _cut_of(
    files: dict[str, File], names: Sequence[str], grades: FileGrades
) -> Revision:
    return Revision(
        alternative="a",
        revision=0,
        parent=None,
        command="grades",
        settings=ProjectSettings(look=Look(preset=None)),
        clips=[
            _whole_file(number, name, files[name], grades.files.get(name, FileGrade()))
            for number, name in enumerate(names, 1)
        ],
    )


def _alone(file: File, entry: FileGrade) -> tuple[Revision, Clip]:
    name = str(file.clip)
    cut = _cut_of({name: file}, [name], FileGrades(files={name: entry}))
    return cut, cut.clips[0]


def sheet(folder: Folder, names: Sequence[str], *, before_only: bool) -> Sheets:
    files = _files(folder)
    chosen = _chosen(files, names)
    cut = _cut_of(files, chosen, load_grades(folder))
    drawable, warnings = sheets.without_missing_cut_outs(
        folder, cut, _planned(folder), chosen
    )
    rows = ("before",) if before_only else ("before", "after")
    columns = min(sheets.GRADE_COLUMNS, len(chosen))
    on_a_page = columns * (ROWS_ON_A_SHEET // len(rows))
    key = short_fingerprint([chosen, rows])
    made = []
    for page, first in enumerate(range(0, len(chosen), on_a_page), 1):
        shown = drawable.model_copy(
            update={"clips": drawable.clips[first : first + on_a_page]}
        )
        picture = sheets.graded_cells(
            folder,
            shown,
            _planned(folder),
            chosen[first : first + on_a_page],
            columns,
            rows,
        )
        made.append(sheets.write_sheet(folder, f"files-{key}-{page}.jpg", picture))
    return Sheets(files=made, warnings=warnings)


def clip_sheet(folder: Folder, name: str, count: int) -> ClipSheet:
    files = _files(folder)
    cut = _cut_of(files, _chosen(files, [name]), load_grades(folder))
    columns = count
    if files[name].kind == "photo":
        count = 1
        columns = min(len(cut.clips[0].zones) + 2, MOST_COLUMNS_FOR_A_PHOTO)
    made = sheets.clip_sheet(
        folder,
        cut,
        _planned(folder),
        1,
        f"file-{name}-{count}.jpg",
        count,
        columns,
    )
    return ClipSheet(files=[made.file], warnings=[], times=made.times, zones=made.zones)


class DrawableFile(NamedTuple):
    file: File
    cut: Revision
    planned: PlannedSize
    warnings: list[str]


def _shaped_like_itself(folder: Folder, name: str) -> DrawableFile:
    files = _files(folder)
    cut = _cut_of(files, _chosen(files, [name]), load_grades(folder))
    drawable, warnings = sheets.without_missing_cut_outs(
        folder, cut, _planned(folder), [name]
    )
    video = files[name].video
    assert video
    width = _planned(folder).width
    height = round(width * video.height / video.width / 2) * 2
    shaped = _planned(folder).model_copy(update={"height": height})
    return DrawableFile(files[name], drawable, shaped, warnings)


def compare_sheet(folder: Folder, name: str, time: float | None = None) -> Sheets:
    file, cut, planned, warnings = _shaped_like_itself(folder, name)
    [clip] = cut.clips
    if time is not None and file.kind == "photo":
        raise UserError(f"{name} is a photo, so it has one moment. Fix: leave out --at")
    if time is not None and time >= clip.out:
        raise UserError(
            f"{name} ends at {clip.out:.2f} s. Fix: give an --at before that"
        )
    label = name if time is None else f"{name} {time:.2f}s"
    picture = sheets.side_by_side(folder, cut, planned, label, time)
    file_name = f"file-{label.replace(' ', '-')}-compare.jpg"
    made = sheets.write_sheet(folder, file_name, picture)
    return Sheets(files=[made], warnings=warnings)


def moving_sheet(
    folder: Folder, name: str, start: float, end: float | None, count: int
) -> Sheets:
    file, cut, planned, warnings = _shaped_like_itself(folder, name)
    [clip] = cut.clips
    if file.kind == "photo":
        raise UserError(f"{name} is a photo, so nothing moves. Fix: pmag grades sheet")
    last = clip.out if end is None else min(end, clip.out)
    if start >= last:
        raise UserError(
            f"There is nothing from {start:g} to {last:g} s. Fix: give --start "
            f"before --end, within the {clip.out:.2f} s of the video"
        )
    times = np.linspace(start, last, count, endpoint=False).round(3).tolist()
    picture = sheets.graded_moments(folder, cut, planned, times)
    file_name = f"file-{name}-moving-{start:.2f}-{last:.2f}-{count}.jpg"
    path = sheets.write_sheet(folder, file_name, picture)
    return Sheets(files=[path], warnings=warnings)


def file_scopes(
    folder: Folder, names: Sequence[str], spot: scopes.Spot | None
) -> dict[str, Any]:
    files = _files(folder)
    chosen = _chosen(files, names)
    if spot and len(chosen) != 1:
        raise UserError("--at is a point in one file. Fix: give one clip name")
    grades = load_grades(folder)
    cut = _cut_of(files, chosen, grades)
    by_id = {file.id: file for file in files.values()}
    planned = _planned(folder)
    if spot:
        point = scopes.clip_point(folder, cut, planned, by_id, 1, spot)
        return {"clips": [{"clip": chosen[0], "point": point.model_dump(mode="json")}]}
    measured = scopes.Scopes(
        clips=[
            scopes.clip_scopes(
                folder,
                cut,
                planned,
                by_id,
                number,
                name,
                None,
                frames=1 if files[name].kind == "photo" else scopes.FRAMES_PER_SHOT,
                measure_graded=name in grades.files,
            )
            for number, name in enumerate(chosen, 1)
        ],
        project=scopes.project_tones(folder),
    )
    answer = measured.model_dump(
        mode="json", exclude={"clips": {"__all__": {"footage", "point"}}}
    )
    for name, each in zip(chosen, answer["clips"], strict=True):
        if name not in grades.files:
            del each["graded"]
    if measured.project is None:
        del answer["project"]
    return answer


def copy_paths(
    folder: Folder, files: dict[str, File], written: WrittenCopies
) -> dict[str, str]:
    def plain(file: File) -> PurePosixPath:
        path = PurePosixPath(file.path)
        ending = ".jpg" if file.kind == "photo" else ".mp4"
        return PLACE / path.parent / f"{path.stem}{ending}"

    def with_extension(file: File, path: PurePosixPath) -> PurePosixPath:
        extension = PurePosixPath(file.path).suffix[1:].lower()
        return path.with_name(f"{path.stem}-{extension}{path.suffix}")

    paths = _kept_names(folder, files, written)
    taken = {_same_on_disk(path) for path in paths.values()}
    shared = Counter(_same_on_disk(plain(file)) for file in files.values())
    for name, file in files.items():
        if name in paths:
            continue
        path = plain(file)
        if shared[_same_on_disk(path)] > 1 or _same_on_disk(path) in taken:
            path = with_extension(file, path)
        while _same_on_disk(path) in taken:
            path = path.with_name(f"{path.stem}-{name}{path.suffix}")
        taken.add(_same_on_disk(path))
        paths[name] = str(path)
    return {name: paths[name] for name in files}


def _same_on_disk(path: str | PurePosixPath) -> str:
    """A Mac disk takes names that differ only in case or Unicode form as one."""
    return unicodedata.normalize("NFC", str(path)).casefold()


def _kept_names(
    folder: Folder, files: dict[str, File], written: WrittenCopies
) -> dict[str, str]:
    """A record from someone else's folder must not name an original to write over."""
    ours: dict[str, list[tuple[int, str]]] = {}
    for relative, copy in written.copies.items():
        path = PurePosixPath(relative)
        if not path.is_relative_to(PLACE) or ".." in path.parts:
            continue
        if stamp := _our_stamp(folder, written, relative):
            ours.setdefault(copy.file, []).append((stamp.mtime_ns, relative))
    kept: dict[str, str] = {}
    taken: set[str] = set()
    for name, file in files.items():
        for _, relative in sorted(ours.get(file.id, []), reverse=True):
            if _same_on_disk(relative) not in taken:
                taken.add(_same_on_disk(relative))
                kept[name] = relative
                break
    return kept


def _made_from(folder: Folder, found: Presets, file: File, entry: FileGrade) -> str:
    wanted: list[object] = [
        GRADED_COPY_VERSION,
        file.id,
        entry.model_dump(mode="json"),
        zones.ZONES_VERSION,
        shape_follow.FOLLOW_VERSION,
        colour.GRADE_MATHS_VERSION,
        colour.GRADE_LUT_POINTS,
        found.graded_copy.model_dump(),
    ]
    if any(zone.object for zone in entry.zones):
        wanted.append(cutout_inputs(folder))
    if file.kind == "video":
        wanted += [colour.to_rgb(folder, file), found.audio.bitrate_kbps]
    return fingerprint(wanted)


def _our_stamp(folder: Folder, written: WrittenCopies, relative: str) -> Stamp | None:
    path = folder.root / relative
    copy = written.copies.get(relative)
    if not copy or os.path.islink(path) or not os.path.isfile(path):
        return None
    stat = path.stat()
    for stamp in (copy, copy.previous):
        if stamp and (stamp.size, stamp.mtime_ns) == (stat.st_size, stat.st_mtime_ns):
            return Stamp(
                made_from=stamp.made_from, size=stamp.size, mtime_ns=stamp.mtime_ns
            )
    return None


def _copy_state(
    folder: Folder, written: WrittenCopies, relative: str, made_from: str | None
) -> CopyState:
    path = folder.root / relative
    if not os.path.lexists(path):
        return "none"
    stamp = _our_stamp(folder, written, relative)
    if not stamp:
        return "not_ours"
    return "current" if stamp.made_from == made_from else "old"


def _not_ours(relative: str) -> str:
    return (
        f"{relative} is there and isn't pmag's own copy, so it is left alone. "
        "Fix: move or rename it, then export again"
    )


def _destination(folder: Folder, relative: str) -> Path:
    if ".." in PurePosixPath(relative).parts:
        raise UserError(f"{relative} leads out of {PLACE}. Fix: pmag scan")
    path = folder.root / relative
    refuse_links(path, below=folder.root)
    if path.is_symlink():
        raise UserError(f"{path} is a link. Fix: remove the link.")
    return path


class CopyTiming(NamedTuple):
    fps: float
    frames: int


class _ToMake(NamedTuple):
    relative: str
    entry: FileGrade
    made_from: str
    timing: CopyTiming


class _Work(NamedTuple):
    files: dict[str, File]
    todo: dict[str, _ToMake]
    left: LeftOut


def _work(folder: Folder, names: Sequence[str]) -> _Work:
    files = _files(folder)
    grades, written = load_grades(folder), _load_written_copies(folder)
    found = presets(folder)
    paths = copy_paths(folder, files, written)
    work = _Work(files, {}, LeftOut())
    for name in _chosen(files, names):
        entry = grades.files.get(name)
        if entry is None:
            work.left.undecided.append(name)
            continue
        try:
            made_from = _made_from(folder, found, files[name], entry)
            _destination(folder, paths[name])
            state = _copy_state(folder, written, paths[name], made_from)
            if state in ("none", "old"):
                timing = _timing_of_copy(folder, files[name])
                work.todo[name] = _ToMake(paths[name], entry, made_from, timing)
        except Exception as error:  # noqa: BLE001
            work.left.failed[name] = _reason(error)
            continue
        if state == "current":
            work.left.current.append(name)
        elif state == "not_ours":
            work.left.not_ours[name] = _not_ours(paths[name])
    return work


def _timing_of_copy(folder: Folder, file: File) -> CopyTiming:
    assert file.video
    if file.kind == "photo":
        return CopyTiming(file.video.fps, 1)
    return copy_timing(file.video, original(folder, file))


def _reason(error: Exception) -> str:
    return str(error) if isinstance(error, UserError) else in_words(error)


def _estimated_bytes(found: Presets, file: File, fps: float) -> float:
    assert file.video
    pixels = file.video.width * file.video.height
    if file.kind == "photo":
        return pixels * ESTIMATED_JPEG_BYTES_PER_PIXEL
    per_second = (
        _video_bits_per_second(found, file, fps) + found.audio.bitrate_kbps * 1000
    )
    return per_second * file.video.duration / 8


def _video_bits_per_second(found: Presets, file: File, fps: float) -> float:
    assert file.video
    pixels = file.video.width * file.video.height
    return found.graded_copy.bits_per_pixel * pixels * fps


def copy_timing(video: Video, original: Path) -> CopyTiming:
    nominal = video.nominal_fps
    if not video.fps * NOMINAL_RATE_MARGIN < nominal <= HIGHEST_NOMINAL_RATE:
        return _timing_over(video.duration, video.fps)
    since_start = (time - video.start for time in picture_times(original))
    times = [time for time in since_start if 0 <= round(time, 6) < video.duration]
    if not times:
        return _timing_over(video.duration, nominal)
    divisors = range(math.ceil(nominal / video.fps), 1, -1)
    slowest_first = (nominal / divisor for divisor in divisors)
    fps = next((rate for rate in slowest_first if _fits(times, rate)), nominal)
    frames_to_the_last_picture = _frame_of_picture(times[-1], fps) + 1
    return CopyTiming(
        fps, max(frames_to_the_last_picture, frame_at(video.duration, fps))
    )


def _timing_over(duration: Seconds, fps: float) -> CopyTiming:
    return CopyTiming(fps, max(1, frame_at(duration, fps)))


def _fits(times: list[Seconds], rate: float) -> bool:
    frames = [_frame_of_picture(time, rate) for time in times]
    if len(set(frames)) < len(frames):
        return False
    # 59.94 counts as 60.
    return round(rate) >= SCREEN_FPS or all(
        abs(frame / rate - time) <= MOST_SECONDS_OFF
        for frame, time in zip(frames, times, strict=True)
    )


def _frame_of_picture(time: Seconds, rate: float) -> int:
    # As on_reel_frames does it: ffmpeg counts in whole microseconds, and its fps filter
    # takes halves away from zero.
    microseconds = round((time + PAST_HALFWAY_SECONDS) * 1_000_000)
    seconds = Fraction(microseconds, 1_000_000)
    return math.floor(seconds * frame_rate(rate) + Fraction(1, 2))


def _totals(folder: Folder, work: _Work) -> tuple[float, float]:
    found = presets(folder)
    chosen = [work.files[name] for name in work.todo]
    seconds = sum(
        file.video.duration for file in chosen if file.video and file.kind == "video"
    )
    size = sum(
        _estimated_bytes(found, work.files[name], each.timing.fps)
        for name, each in work.todo.items()
    )
    return seconds, size


def plan_export(folder: Folder, names: Sequence[str]) -> ExportPlan:
    work = _work(folder, names)
    seconds, size = _totals(folder, work)
    return ExportPlan(
        **dict(work.left),
        to_make=list(work.todo),
        video_seconds=round(seconds, 2),
        estimated_mb=round(size / 1e6, 1),
        place=str(folder.root / PLACE),
    )


def export(folder: Folder, names: Sequence[str]) -> Exported:
    required_tools("ffmpeg", "ffprobe", "exiftool")
    _chosen(_files(folder), names)
    stamps = folder.artifacts / "stamps"
    step = Step("grades", stamps, dict)
    settings = folder_settings(folder).health
    cancelled = (
        "The export was cancelled, and the copies that are done stay. "
        "Fix: pmag grades export to go on"
    )
    with cancellable(step.stamps, cancelled):
        health.wait_for_room("exporting", settings)
        with locked(folder.state / "stamps/grades.lock"), job(folder, step):
            work = _work(folder, names)
            _refuse_full_disk(folder, work)
            made = {}
            for name, each in work.todo.items():
                health.require_room(settings)
                try:
                    _copy(folder, work.files[name], each)
                    made[name] = str(folder.root / each.relative)
                except health.ShortOfMemory:
                    raise
                except Exception as error:  # noqa: BLE001
                    work.left.failed[name] = _reason(error)
    return Exported(**dict(work.left), made=made, place=str(folder.root / PLACE))


def _refuse_full_disk(folder: Folder, work: _Work) -> None:
    _, needed = _totals(folder, work)
    free = shutil.disk_usage(folder.root).free
    if needed > free:
        raise UserError(
            f"The copies need about {needed / 1e9:.1f} GB and the disk has "
            f"{free / 1e9:.1f} GB free. Fix: make room, or export fewer: "
            f"{and_joined(list(work.todo)[:2])}"
        )


def _copy(folder: Folder, file: File, wanted: _ToMake) -> None:
    relative, entry, made_from, timing = wanted
    target = _destination(folder, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    cache = folder.state / "cache"
    refuse_own_link(cache)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=cache) as scratch:
        new = Path(scratch).resolve() / f"copy{target.suffix}"
        if file.kind == "photo":
            _photo_copy(folder, file, entry, new)
        else:
            _video_copy(folder, file, entry, timing, new)
        _move_into_place(folder, file, new, relative, made_from)


def _move_into_place(
    folder: Folder, file: File, new: Path, relative: str, made_from: str
) -> None:
    with locked(folder.state / "stamps/graded-copies.lock"):
        written = _load_written_copies(folder)
        target = _destination(folder, relative)
        if _copy_state(folder, written, relative, made_from) == "not_ours":
            raise UserError(_not_ours(relative))
        _save_record_before_the_move(folder, written, file, new, relative, made_from)
        new.replace(target)


def _save_record_before_the_move(
    folder: Folder,
    written: WrittenCopies,
    file: File,
    new: Path,
    relative: str,
    made_from: str,
) -> None:
    stat = new.stat()
    written.copies[relative] = WrittenCopy(
        made_from=made_from,
        size=stat.st_size,
        mtime_ns=stat.st_mtime_ns,
        file=file.id,
        previous=_our_stamp(folder, written, relative),
    )
    written.save(_copies_path(folder))


def _video_copy(
    folder: Folder, file: File, entry: FileGrade, timing: CopyTiming, new: Path
) -> None:
    video = file.video
    assert video
    colour.check_lut(folder, file)
    source = original(folder, file)
    found = presets(folder)
    fps, frames = timing
    cut, clip = _alone(file, entry)
    graded = clip_grading(
        folder,
        clip,
        file,
        cut,
        fps,
        lambda filmed: places_of_shot(
            clip, file, fps, Playback(1), (0, frames), None, filmed
        ),
    )
    filters, _ = prepare(
        folder,
        file,
        WHOLE,
        (video.width, video.height),
        fps,
        cut.settings.look,
        True,
        Playback(1),
        (0, frames),
        None,
        # The mask is timed in this base. Another spelling of 30000/1001 can differ
        # in its last digit, and maskedmerge then shows the mask a frame late.
        grading=f"settb=1/{fps},setpts=N,{graded.grading}",
        zoned=graded.zoned,
    )
    # Files can state a length for the last picture that ends before its frame in the
    # copy. ffmpeg's fps filter then drops it. The hold is counted in frames: H.264 can
    # state a lower rate than the file's, at which a stop_duration rounds to 0.
    filmed_frames_in_one_of_the_copy = math.ceil(video.nominal_fps / fps)
    last_picture_held = f"tpad=stop={filmed_frames_in_one_of_the_copy}:stop_mode=clone,"
    filters = (
        f"{last_picture_held}{filters}{OUT},setparams={BT709_LIMITED},"
        "tpad=stop=-1:stop_mode=clone"
    )
    bitrate = _video_bits_per_second(found, file, fps) / 1e6
    taken = []
    if file.taken:
        when = file.taken.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        taken = ["-metadata", f"creation_time={when}"]
    sound = f"aresample=async=1:first_pts=0,apad,atrim=end={frames / fps:.6f}"
    mapped = []
    if track := best_track(probe_sound(source)):
        mapped = ["-map", f"0:a:{track.number}"]
        if track.channels > MOST_AAC_CHANNELS:
            sound = f"{_stereo_mix(track.channels)},{sound}"
    options = [
        *("-map", "0:V:0", *mapped),
        *("-vf", filters, "-frames:v", str(frames), "-r", str(fps)),
        *h264(round(bitrate, 3), keyframe_every=max(1, round(fps * 2))),
        *("-af", sound, "-c:a", "aac", "-b:a", f"{found.audio.bitrate_kbps}k"),
        *taken,
        *("-map_chapters", "-1", "-movflags", "+faststart"),
    ]
    run_tool(
        "ffmpeg",
        *decoder(),
        *("-ss", f"{max(0.0, video.start):.6f}", "-i", source),
        *with_long_filters_in_files(folder, options),
        output=new,
        folder=new.parent,
        timeout=120 + 60 * video.duration,
        while_working=True,
    )


def _stereo_mix(channels: int) -> str:
    """`-ac 2` fails for channels without a stated layout, as recorders write them."""
    left, right = (
        "+".join(f"c{number}" for number in range(side, channels, 2)) for side in (0, 1)
    )
    return f"pan=stereo|c0<{left}|c1<{right}"


def _photo_copy(folder: Folder, file: File, entry: FileGrade, new: Path) -> None:
    video = file.video
    assert video
    source = original(folder, file)
    cut, clip = _alone(file, entry)
    fps = video.fps
    graded = clip_grading(folder, clip, file, cut, fps, lambda _: [0])
    picture = main_picture(source)
    zoned = ""
    if graded.zoned:
        zoned = graded.zoned.filters("", (video.width, video.height), fps)
    filters = (
        f"{turn_filter(source)}sidedata=mode=delete:type=DISPLAYMATRIX,"
        f"scale={video.width}:{video.height}:flags={EXACT_SCALING},"
        f"format=gbrp16le,format=gbrpf32le,settb=1/{fps},setpts=N,"
        f"{graded.grading}{zoned}format=bgr24"
    )
    raw = run_tool(
        "ffmpeg",
        *upright_still_input(source, picture),
        *("-i", source),
        *with_long_filters_in_files(folder, still_filters(picture, filters)),
        *("-frames:v", "1", "-pix_fmt", "bgr24", "-f", "rawvideo"),
        allow_stills=True,
        timeout=300,
        while_working=True,
    )
    pixels = np.frombuffer(raw, np.uint8).reshape(video.height, video.width, 3)
    quality = [cv2.IMWRITE_JPEG_QUALITY, presets(folder).graded_copy.jpeg_quality]
    sampling = [
        cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
        cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444,
    ]
    written, encoded = cv2.imencode(".jpg", pixels, quality + sampling)
    if not written:
        raise UserError(
            f"{file.path} can't be written as a JPEG. "
            "Fix: export the other files by name and leave this one out"
        )
    new.write_bytes(encoded.tobytes())
    _keep_profile_and_date(source, new)


def _keep_profile_and_date(source: Path, copy: Path) -> None:
    """Only these two: any other tag can say where or by whom the photo was taken."""
    shown = run_tool("exiftool", "-j", "-ICC_Profile:ColorSpaceData", source)
    wanted = ["-DateTimeOriginal"]
    # The pixels are RGB now, so a grey or CMYK profile would be wrong.
    if str(json.loads(shown)[0].get("ColorSpaceData", "")).strip() == "RGB":
        wanted.append("-icc_profile")
    else:
        # exiftool makes the Exif block with ColorSpace=Uncalibrated.
        wanted.append("-ColorSpace=sRGB")
    run_tool(
        "exiftool",
        "-q",
        "-overwrite_original",
        # exiftool reads % in this name as a code of its own.
        *("-TagsFromFile", str(source).replace("%", "%%")),
        *wanted,
        copy,
    )
