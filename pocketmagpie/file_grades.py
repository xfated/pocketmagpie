import json
import shutil
import tempfile
from collections import Counter
from collections.abc import Sequence
from datetime import UTC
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
from pocketmagpie.machines import cancellable, job
from pocketmagpie.presets import Presets, decoder, h264, presets
from pocketmagpie.project import Look, ProjectSettings, project_folder
from pocketmagpie.proxies import BT709_LIMITED, clips, turn_filter
from pocketmagpie.render import (
    PlannedSize,
    clip_grading,
    frames_of_shot,
    with_long_filters_in_files,
)
from pocketmagpie.scan import File, library, original
from pocketmagpie.state import (
    Folder,
    State,
    Step,
    UserError,
    and_joined,
    fingerprint,
    folder_settings,
    frame_at,
    locked,
    refuse_links,
    refuse_unknown_clip,
    short_fingerprint,
)
from pocketmagpie.timing import Playback
from pocketmagpie.tools import (
    main_picture,
    required_tools,
    run_tool,
    still_filters,
    still_input,
)
from pocketmagpie.zones import Zones, late_problem

GRADED_COPY_VERSION = 1
PLACE = PurePosixPath("Exports/Graded")
ROWS_ON_A_SHEET = 6
MOST_COLUMNS_FOR_A_PHOTO = 3
WHOLE = 0.0, 0.0, 1.0, 1.0
EXACT_SCALING = "lanczos+accurate_rnd+full_chroma_int"
# About 6 MB for a 12 MP photo at quality 95 and 4:4:4. A guess, not measured.
ESTIMATED_JPEG_BYTES_PER_PIXEL = 0.5

CopyState = Literal["none", "current", "old"]


class FileGrade(State):
    grade: Grade = Field(default_factory=Grade)
    zones: Zones = Field(default_factory=list)


class FileGrades(State):
    files: dict[str, FileGrade] = Field(default_factory=dict)


class WrittenCopy(State):
    made: str
    size: int
    mtime_ns: int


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


class Exported(State):
    made: dict[str, str]
    current: list[str]
    undecided: list[str]
    not_ours: dict[str, str]
    failed: dict[str, str]
    place: str


class ExportPlan(State):
    to_make: list[str]
    current: list[str]
    undecided: list[str]
    not_ours: dict[str, str]
    failed: dict[str, str]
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


def _written(folder: Folder) -> WrittenCopies:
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
    grades, written, found = load_grades(folder), _written(folder), presets(folder)
    paths = copy_paths(files)
    listed = []
    for name in _chosen(files, names):
        file, entry = files[name], grades.files.get(name)
        assert file.video
        made = _made_or_none(folder, found, file, entry)
        state = _copy_state(folder, written, paths[name], made)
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
                copy="none" if state == "not_ours" else state,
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


def _made_or_none(
    folder: Folder, found: Presets, file: File, entry: FileGrade | None
) -> str | None:
    if entry is None:
        return None
    try:
        return _made(folder, found, file, entry)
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


def sheet(folder: Folder, names: Sequence[str], *, before_only: bool) -> Sheets:
    files = _files(folder)
    chosen = _chosen(files, names)
    cut = _cut_of(files, chosen, load_grades(folder))
    drawable, warnings = sheets.without_missing_cut_outs(folder, cut, chosen)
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


def file_scopes(
    folder: Folder, names: Sequence[str], spot: scopes.Spot | None
) -> scopes.Scopes:
    files = _files(folder)
    chosen = _chosen(files, names)
    if spot and len(chosen) != 1:
        raise UserError("--at is a point in one file. Fix: give one clip name")
    cut = _cut_of(files, chosen, load_grades(folder))
    by_id = {file.id: file for file in files.values()}
    planned = _planned(folder)
    return scopes.Scopes(
        clips=[
            scopes.clip_scopes(folder, cut, planned, by_id, number, name, spot)
            for number, name in enumerate(chosen, 1)
        ],
        project=scopes.project_tones(folder),
    )


def copy_paths(files: dict[str, File]) -> dict[str, str]:
    def plain(file: File) -> PurePosixPath:
        path = PurePosixPath(file.path)
        ending = ".jpg" if file.kind == "photo" else ".mp4"
        return PLACE / path.parent / f"{path.stem}{ending}"

    def with_extension(file: File, path: PurePosixPath) -> PurePosixPath:
        extension = PurePosixPath(file.path).suffix[1:].lower()
        return path.with_name(f"{path.stem}-{extension}{path.suffix}")

    wanted = {name: plain(file) for name, file in files.items()}
    shared = Counter(str(path).casefold() for path in wanted.values())
    for name, path in wanted.items():
        if shared[str(path).casefold()] > 1:
            wanted[name] = with_extension(files[name], path)
    taken: set[str] = set()
    for name, path in wanted.items():
        if str(path).casefold() in taken:
            path = path.with_name(f"{path.stem}-{name}{path.suffix}")
        taken.add(str(path).casefold())
        wanted[name] = path
    return {name: str(path) for name, path in wanted.items()}


def _made(folder: Folder, found: Presets, file: File, entry: FileGrade) -> str:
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


def _copy_state(
    folder: Folder, written: WrittenCopies, relative: str, made: str | None
) -> CopyState | Literal["not_ours"]:
    path = folder.root / relative
    if not path.exists() and not path.is_symlink():
        return "none"
    ours = written.copies.get(relative)
    if not ours or path.is_symlink() or not path.is_file():
        return "not_ours"
    stat = path.stat()
    if (stat.st_size, stat.st_mtime_ns) != (ours.size, ours.mtime_ns):
        return "not_ours"
    return "current" if ours.made == made else "old"


def _not_ours(relative: str) -> str:
    return (
        f"{relative} is there and isn't the copy pmag wrote, so it is left alone. "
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


class _Work(NamedTuple):
    files: dict[str, File]
    todo: dict[str, tuple[str, FileGrade, str]]
    current: list[str]
    undecided: list[str]
    not_ours: dict[str, str]
    failed: dict[str, str]


def _work(folder: Folder, names: Sequence[str]) -> _Work:
    files = _files(folder)
    grades, written, found = load_grades(folder), _written(folder), presets(folder)
    paths = copy_paths(files)
    work = _Work(files, {}, [], [], {}, {})
    for name in _chosen(files, names):
        entry = grades.files.get(name)
        if entry is None:
            work.undecided.append(name)
            continue
        try:
            made = _made(folder, found, files[name], entry)
            _destination(folder, paths[name])
            state = _copy_state(folder, written, paths[name], made)
        except (UserError, OSError) as error:
            work.failed[name] = str(error)
            continue
        if state == "current":
            work.current.append(name)
        elif state == "not_ours":
            work.not_ours[name] = _not_ours(paths[name])
        else:
            work.todo[name] = paths[name], entry, made
    return work


def _estimated_bytes(found: Presets, file: File) -> float:
    assert file.video
    pixels = file.video.width * file.video.height
    if file.kind == "photo":
        return pixels * ESTIMATED_JPEG_BYTES_PER_PIXEL
    per_second = _video_bits_per_second(found, file) + found.audio.bitrate_kbps * 1000
    return per_second * file.video.duration / 8


def _video_bits_per_second(found: Presets, file: File) -> float:
    assert file.video
    pixels = file.video.width * file.video.height
    return found.graded_copy.bits_per_pixel * pixels * file.video.fps


def _totals(folder: Folder, work: _Work) -> tuple[float, float]:
    found = presets(folder)
    chosen = [work.files[name] for name in work.todo]
    seconds = sum(
        file.video.duration for file in chosen if file.video and file.kind == "video"
    )
    return seconds, sum(_estimated_bytes(found, file) for file in chosen)


def plan_export(folder: Folder, names: Sequence[str]) -> ExportPlan:
    work = _work(folder, names)
    seconds, size = _totals(folder, work)
    return ExportPlan(
        to_make=list(work.todo),
        current=work.current,
        undecided=work.undecided,
        not_ours=work.not_ours,
        failed=work.failed,
        video_seconds=round(seconds, 2),
        estimated_mb=round(size / 1e6, 1),
        place=str(folder.root / PLACE),
    )


def export(folder: Folder, names: Sequence[str]) -> Exported:
    required_tools("ffmpeg", "ffprobe", "exiftool")
    _chosen(_files(folder), names)
    step = Step("grades", project_folder(folder) / "stamps", dict)
    settings = folder_settings(folder).health
    with cancellable(step.stamps):
        health.wait_for_room("exporting", settings)
        with job(step):
            work = _work(folder, names)
            _refuse_full_disk(folder, work)
            made = {}
            for name, (relative, entry, fingerprinted) in work.todo.items():
                health.require_room(settings)
                try:
                    _copy(folder, work.files[name], entry, relative, fingerprinted)
                    made[name] = str(folder.root / relative)
                except health.ShortOfMemory:
                    raise
                except (UserError, OSError) as error:
                    work.failed[name] = str(error)
    return Exported(
        made=made,
        current=work.current,
        undecided=work.undecided,
        not_ours=work.not_ours,
        failed=work.failed,
        place=str(folder.root / PLACE),
    )


def _refuse_full_disk(folder: Folder, work: _Work) -> None:
    _, needed = _totals(folder, work)
    free = shutil.disk_usage(folder.root).free
    if needed > free:
        raise UserError(
            f"The copies need about {needed / 1e9:.1f} GB and the disk has "
            f"{free / 1e9:.1f} GB free. Fix: make room, or export fewer: "
            f"{and_joined(list(work.todo)[:2])}"
        )


def _copy(
    folder: Folder, file: File, entry: FileGrade, relative: str, made: str
) -> None:
    target = _destination(folder, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=target.parent) as scratch:
        new = Path(scratch).resolve() / f"copy{target.suffix}"
        if file.kind == "photo":
            _photo_copy(folder, file, entry, new)
        else:
            _video_copy(folder, file, entry, new)
        _move_into_place(folder, new, relative, made)


def _move_into_place(folder: Folder, new: Path, relative: str, made: str) -> None:
    with locked(folder.state / "stamps/graded-copies.lock"):
        written = _written(folder)
        target = _destination(folder, relative)
        if _copy_state(folder, written, relative, made) == "not_ours":
            raise UserError(_not_ours(relative))
        stat = new.stat()
        new.replace(target)
        written.copies[relative] = WrittenCopy(
            made=made, size=stat.st_size, mtime_ns=stat.st_mtime_ns
        )
        written.save(_copies_path(folder))


def _video_copy(folder: Folder, file: File, entry: FileGrade, new: Path) -> None:
    video = file.video
    assert video
    colour.check_lut(folder, file)
    source = original(folder, file)
    found = presets(folder)
    fps = video.fps
    frames = max(1, frame_at(video.duration, fps))
    clip = _whole_file(1, str(file.clip), file, entry)
    cut = _cut_of({str(file.clip): file}, [str(file.clip)], FileGrades())
    graded = clip_grading(
        folder,
        clip,
        file,
        cut,
        fps,
        lambda filmed: frames_of_shot(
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
    filters += f"{OUT},setparams={BT709_LIMITED},tpad=stop=-1:stop_mode=clone"
    bitrate = _video_bits_per_second(found, file) / 1e6
    taken = []
    if file.taken:
        when = file.taken.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        taken = ["-metadata", f"creation_time={when}"]
    sound = f"aresample=async=1:first_pts=0,apad,atrim=end={frames / fps:.6f}"
    options = [
        *("-map", "0:V:0", "-map", "0:a:0?"),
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


def _photo_copy(folder: Folder, file: File, entry: FileGrade, new: Path) -> None:
    video = file.video
    assert video
    source = original(folder, file)
    clip = _whole_file(1, str(file.clip), file, entry)
    cut = _cut_of({str(file.clip): file}, [str(file.clip)], FileGrades())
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
        # Without a specifier, -noautorotate leaves a HEIF grid turned by its irot box.
        f"-noautorotate:{picture}",
        *("-display_rotation", "0"),
        *still_input(source),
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
    new.write_bytes(cv2.imencode(".jpg", pixels, quality + sampling)[1].tobytes())
    _keep_profile_and_date(source, new)


def _keep_profile_and_date(source: Path, copy: Path) -> None:
    """Only these two: any other tag can say where or by whom the photo was taken."""
    shown = run_tool("exiftool", "-j", "-ICC_Profile:ColorSpaceData", source)
    wanted = ["-DateTimeOriginal"]
    # The pixels are RGB now, so a grey or CMYK profile would be wrong.
    if str(json.loads(shown)[0].get("ColorSpaceData", "")).strip() == "RGB":
        wanted.append("-icc_profile")
    run_tool(
        "exiftool",
        "-q",
        "-overwrite_original",
        # exiftool reads % in this name as a code of its own.
        *("-TagsFromFile", str(source).replace("%", "%%")),
        *wanted,
        copy,
    )
