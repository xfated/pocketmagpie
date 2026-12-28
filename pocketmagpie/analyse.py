import errno
import os
import sys
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from itertools import count, groupby, islice, pairwise
from math import ceil
from pathlib import Path
from threading import Event
from typing import Literal, NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import subjects, tools
from pocketmagpie.colour import Tone, measure_tone
from pocketmagpie.framing import Subject, can_find_subjects, find_subjects_in
from pocketmagpie.motion import (
    MotionReport,
    MotionStep,
    Move,
    Movement,
    Segment,
    motion_report,
    movement_of,
    second_steps,
    segments_of,
    steps_between,
    window_edges,
)
from pocketmagpie.presets import fit
from pocketmagpie.proxies import clips, proxy_fps, proxy_path, ready_proxy
from pocketmagpie.scan import File, moving_video
from pocketmagpie.state import (
    Folder,
    HighlightsSettings,
    MotionSettings,
    Seconds,
    State,
    Step,
    UserError,
    clamp_range,
    clip_fix,
    folder_settings,
)
from pocketmagpie.tools import ToolError, run_tool, stream_values

Frames = NDArray[np.uint8]

MEASURING_VERSION = 6
PHOTO_SCORES_VERSION = "2"
TARGET_FPS = 10
LONG_EDGE = 320
SUBJECT_EDGE = 640  # Small people are missed in smaller pictures.
CHUNK_SECONDS = 60
WINDOW_SECONDS = 4
# On 4 cores of a PC, loading the subject finder took as long as looking at 25 seconds.
SECONDS_LOOKED_AT_ONCE = 120
CLIPS_READ_AT_ONCE = 4
RAW_GREY = ("-pix_fmt", "gray", "-f", "rawvideo")
RAW_PICTURES = ("-pix_fmt", "rgb24", "-f", "rawvideo")


class Scores(State):
    steadiness: float
    sharpness: float
    exposure: float
    motion: float

    @property
    def total(self) -> float:
        return round(
            0.4 * self.steadiness + 0.35 * self.sharpness + 0.25 * self.exposure, 3
        )

    @property
    def total_without_steadiness(self) -> float:
        return round((0.35 * self.sharpness + 0.25 * self.exposure) / 0.6, 3)


Look = Literal["dark", "soft", "shaky"]


class RoughStretch(State):
    start: Seconds
    end: Seconds
    look: Look


class Features(State):
    seconds: list[Scores] = Field(min_length=1)
    length: Seconds
    subjects: list[list[Subject]]
    tones: list[Tone]
    steps: list[MotionStep] = Field(default_factory=list)


class Shot(State):
    id: str
    file: str
    in_: Seconds = Field(alias="in")
    out: Seconds
    scores: Scores
    total: float
    entry: Move | None = None
    exit: Move | None = None


class Shots(State):
    shots: list[Shot]
    lengths: dict[str, Seconds]
    subjects: dict[str, list[list[Subject]]] = Field(default_factory=dict)
    tones: dict[str, list[Tone]] = Field(default_factory=dict)


class ScoresOfEachSecond(State):
    by_file: dict[str, list[Scores]] = Field(default_factory=dict)


def _shots_path(folder: Folder) -> Path:
    return folder.analysis / "shots.json"


def _seconds_path(folder: Folder) -> Path:
    return folder.analysis / "seconds.json"


def load_scores_of_each_second(folder: Folder) -> ScoresOfEachSecond:
    path = _seconds_path(folder)
    return ScoresOfEachSecond.load(path) if path.exists() else ScoresOfEachSecond()


def analysed(folder: Folder) -> bool:
    return _shots_path(folder).exists()


def footage_length(lengths: dict[str, Seconds], file: File) -> Seconds:
    if file.id not in lengths:
        raise UserError(
            f"{file.clip} was added since pmag analyse last ran. Fix: pmag analyse"
        )
    return lengths[file.id]


def load_shots(folder: Folder) -> Shots:
    path = _shots_path(folder)
    if not path.exists():
        raise UserError("The shots are missing. Fix: pmag analyse")
    return Shots.load(path)


def seconds_during[T](seconds: list[T], begin: Seconds, end: Seconds) -> list[T]:
    first = min(int(begin + 1e-4), len(seconds) - 1)
    return seconds[first : max(ceil(end - 1e-4), first + 1)]


def analyse_step(folder: Folder) -> Step:
    def inputs() -> dict[str, str]:
        files = clips(folder)
        found = {str(file.clip): _features_path(folder, file).stem for file in files}
        motion = folder_settings(folder).motion
        has_photo = any(file.kind == "photo" for file in files)
        photo_scores = {"photo_scores": PHOTO_SCORES_VERSION} if has_photo else {}
        return found | {"motion": motion.model_dump_json()} | photo_scores

    return Step("analyse", folder.analysis / "stamps", inputs)


def analyse(folder: Folder) -> Shots:
    def work() -> tuple[Shots, list[Path]]:
        files = clips(folder)
        measured = list(zip(files, features_of_clips(folder, files), strict=True))
        motion = folder_settings(folder).motion
        found = [shot for each in measured for shot in best_windows(*each, motion)]
        shots = Shots(
            shots=sorted(found, key=lambda shot: (-shot.total, shot.id)),
            lengths={
                file.id: min(file.video.duration, features.length)
                for file, features in measured
                if file.video
            },
            subjects={file.id: features.subjects for file, features in measured},
            tones={file.id: features.tones for file, features in measured},
        )
        path = _shots_path(folder)
        shots.save(path)
        by_file = {file.id: features.seconds for file, features in measured}
        ScoresOfEachSecond(by_file=by_file).save(_seconds_path(folder))
        return shots, [path, _seconds_path(folder)]

    return analyse_step(folder).run(work)


def best_windows(file: File, features: Features, motion: MotionSettings) -> list[Shot]:
    assert file.video
    seconds, duration = features.seconds, file.video.duration
    length = min(WINDOW_SECONDS, len(seconds))
    windows = [
        (start, _average(seconds[start : start + length]))
        for start in range(len(seconds) - length + 1)
    ]
    chosen: list[tuple[int, Scores]] = []
    for start, scores in sorted(windows, key=lambda w: (-w[1].total, w[0])):
        if all(abs(start - other) >= length for other, _ in chosen):
            chosen.append((start, scores))
    shots = []
    for number, (start, scores) in enumerate(chosen, 1):
        out = (
            round(duration, 3) if len(seconds) == 1 and duration < 1 else start + length
        )
        entry, exit_ = window_edges(features.steps, start, out, motion)
        shots.append(
            Shot(
                id=f"{file.clip}_w{number:02}",
                file=file.id,
                **{"in": start},
                out=out,
                scores=scores,
                total=scores.total_without_steadiness
                if file.kind == "photo"
                else scores.total,
                entry=entry,
                exit=exit_,
            )
        )
    return shots


class Track(NamedTuple):
    shift: NDArray[np.float64]
    scale: float


def measure(frames: Frames, fps: float, tracks: list[Track]) -> Scores:
    size = max(frames.shape[1:])
    light = frames / 255
    clipped = np.mean((frames < 4) | (frames > 251))
    exposure = (1 - abs(light.mean() - 0.45) / 0.55) * (1 - clipped)
    detail = np.mean([cv2.Laplacian(frame, cv2.CV_64F).var() for frame in frames])
    speeds = [track.shift * fps / size for track in tracks]
    shake = np.abs(np.diff(speeds, axis=0)).sum(axis=1).mean() if len(speeds) > 1 else 0
    change = np.abs(np.diff(light, axis=0)).mean() if len(frames) > 1 else 0
    # The scales were chosen so that nine real iPhone clips spread over them.
    scores = {
        "steadiness": np.exp(-shake / 0.05),
        "sharpness": (np.log10(detail + 1) - 1.5) / 2,
        "exposure": exposure,
        "motion": change * fps,
    }
    return Scores(**{k: round(float(np.clip(v, 0, 1)), 3) for k, v in scores.items()})


def track(frames: Frames) -> list[Track]:
    return [_track_pair(a, b) for a, b in pairwise(frames)]


def _track_pair(before: Frames, after: Frames) -> Track:
    points = cv2.goodFeaturesToTrack(before, 200, 0.01, 8)
    if points is None:
        return Track(np.zeros(2), 1.0)
    moved, found, _ = cv2.calcOpticalFlowPyrLK(before, after, points, None)
    kept = found.ravel() == 1
    if not kept.any():
        return Track(np.zeros(2), 1.0)
    shift = np.asarray(np.median((moved - points)[kept], axis=0).ravel())
    return Track(shift, _scale(points[kept].reshape(-1, 2), moved[kept].reshape(-1, 2)))


def _scale(before: NDArray[np.float32], after: NDArray[np.float32]) -> float:
    far = np.linalg.norm(before - before.mean(axis=0), axis=1)
    near = np.linalg.norm(after - after.mean(axis=0), axis=1)
    usable = far > 1
    if not usable.any():
        return 1.0
    return float(np.median(near[usable] / far[usable]))


def _rates(tracks: list[Track], fps: float, size: int) -> NDArray[np.float64]:
    return (
        np.array(
            [[*(t.shift / size), np.log(max(t.scale, 1e-6))] for t in tracks]
        ).reshape(-1, 3)
        * fps
    )


def _average(seconds: list[Scores]) -> Scores:
    names = Scores.model_fields
    return Scores(
        **{
            n: round(sum(getattr(s, n) for s in seconds) / len(seconds), 3)
            for n in names
        }
    )


def _features_path(folder: Folder, file: File) -> Path:
    cache = folder.analysis / "features"
    name = f"{proxy_path(folder, file).stem}-{MEASURING_VERSION}"
    mac_path = cache / f"{name}.json"
    if sys.platform == "darwin" or mac_path.exists():
        return mac_path
    detected = cache / f"{name}-dfine-{subjects.model_list().revision}.json"
    if can_find_subjects() or detected.exists():
        return detected
    return cache / f"{name}-no-subjects.json"


def clip_features(folder: Folder, file: File) -> Features:
    return features_of_clips(folder, [file])[0]


def features_of_clips(folder: Folder, files: list[File]) -> list[Features]:
    paths = {file.id: _features_path(folder, file) for file in files}
    by_id = {file.id: file for file in files}
    missing = [file for id, file in by_id.items() if not paths[id].exists()]
    for together in _looked_at_together(missing):
        _measure_clips(folder, together, paths)
    return [Features.load(paths[file.id]) for file in files]


def _looked_at_together(files: list[File]) -> Iterator[list[File]]:
    for _, same_size in groupby(sorted(files, key=_picture_size), _picture_size):
        together: list[File] = []
        for file in same_size:
            if (
                together
                and _length(together) + _length([file]) > SECONDS_LOOKED_AT_ONCE
            ):
                yield together
                together = []
            together.append(file)
        yield together


def _length(files: list[File]) -> Seconds:
    return sum(file.video.duration for file in files if file.video)


def _picture_size(file: File) -> tuple[int, int]:
    return _size_within(file, SUBJECT_EDGE)


def _measure_clips(folder: Folder, files: list[File], paths: dict[str, Path]) -> None:
    with tempfile.TemporaryDirectory(prefix="pmag-look-") as made:
        looks = _look_at_all(folder, files, Path(made).resolve())
        pictures = (picture for look in looks for picture in look.pictures)
        found = iter(find_subjects_in(pictures, folder_settings(folder).health))
        for file, look in zip(files, looks, strict=True):
            look.features.subjects = list(islice(found, len(look.pictures)))
            look.features.save(paths[file.id])


class LookedAt(NamedTuple):
    features: Features
    pictures: list[Frames]


def _look_at_all(folder: Folder, files: list[File], scratch: Path) -> list[LookedAt]:
    stopped = tools.stop.get() or Event()
    outer_stop = tools.stop.set(stopped)
    with ThreadPoolExecutor(CLIPS_READ_AT_ONCE) as threads:
        try:
            looking = [
                threads.submit(copy_context().run, _look, folder, file, scratch)
                for file in files
            ]
            return [look.result() for look in looking]
        except BaseException as error:
            if not isinstance(error, Exception):
                stopped.set()
            threads.shutdown(cancel_futures=True)
            raise
        finally:
            tools.stop.reset(outer_stop)


def _look(folder: Folder, file: File, scratch: Path) -> LookedAt:
    proxy = ready_proxy(folder, file)
    step, fps = _sampling(folder, file)
    seconds, steps = [], []
    pictures: list[Frames] = []
    chunks = _grey_chunks_with_pictures(proxy, file, step, fps, scratch, pictures)
    with _naming_a_damaged_proxy(file, proxy):
        for second, frames in enumerate(_seconds(chunks, fps)):
            tracks = track(frames)
            seconds.append(measure(frames, fps, tracks))
            steps += _second_moves(frames, tracks, fps, second)
        [length] = map(float, stream_values(proxy, "duration"))
    tones = [measure_tone(picture) for picture in pictures]
    features = Features(
        seconds=seconds, length=length, subjects=[], tones=tones, steps=steps
    )
    return LookedAt(features, pictures)


@contextmanager
def _naming_a_damaged_proxy(file: File, proxy: Path) -> Iterator[None]:
    try:
        yield
    except ToolError as error:
        if os.strerror(errno.ENOSPC) in str(error):
            raise UserError(
                f"The disk is full, so {file.clip} couldn't be analysed. Fix: free some "
                "space, then: pmag analyse"
            ) from None
        raise UserError(
            f"The proxy of {file.clip} is damaged ({error}). Fix: delete {proxy}, "
            "then: pmag proxies"
        ) from None


def saved_movements(
    folder: Folder, spans: Sequence[tuple[str, Seconds, Seconds]]
) -> list[Movement | None]:
    files = {str(file.clip): file for file in clips(folder)}
    settings = folder_settings(folder).motion
    paths = {clip: _features_path(folder, files[clip]) for clip, _, _ in spans}
    saved = {clip: _readable_features(path) for clip, path in paths.items()}
    return [
        movement_of(found.steps, found.subjects, settings, start, end)
        if (found := saved[clip])
        else None
        for clip, start, end in spans
    ]


def rough_stretches(
    shots: Shots,
    scores: ScoresOfEachSecond,
    file: File,
    settings: HighlightsSettings,
) -> list[RoughStretch]:
    seconds = scores.by_file.get(file.id)
    if file.kind == "photo" or seconds is None:
        return []
    length = shots.lengths[file.id]
    light = [tone.light for tone in shots.tones[file.id]]
    sharpness = [second.sharpness for second in seconds]
    steadiness = [second.steadiness for second in seconds]
    measures: list[tuple[Look, list[float], float]] = [
        ("dark", light, settings.dark_below),
        ("soft", sharpness, settings.soft_below),
        ("shaky", steadiness, settings.shaky_below),
    ]
    found = [
        RoughStretch(start=start, end=min(end, length), look=look)
        for look, values, below in measures
        for start, end in _runs_below(values, below)
        if start < length
    ]
    return sorted(found, key=lambda each: each.start)


def _runs_below(values: list[float], below: float) -> Iterator[tuple[int, int]]:
    for is_below, run in groupby(range(len(values)), lambda at: values[at] < below):
        if is_below:
            seconds = list(run)
            yield seconds[0], seconds[-1] + 1


def camera_segments(
    folder: Folder, file: File, start: Seconds, end: Seconds
) -> list[Segment]:
    found = _readable_features(_features_path(folder, file))
    steps = found.steps if found else _steps_around(folder, file, start, end)
    inside = steps_between(steps, start, end)
    return segments_of(inside, folder_settings(folder).motion, start, end)


def _steps_around(
    folder: Folder, file: File, start: Seconds, end: Seconds
) -> list[MotionStep]:
    proxy = ready_proxy(folder, file)
    step, fps = _sampling(folder, file)
    first = int(start)
    seconds = _seconds(_grey_chunks(proxy, file, step, first), fps)
    return [
        each
        for second, frames in zip(range(first, ceil(end)), seconds)
        for each in _second_moves(frames, track(frames), fps, second)
    ]


def _sampling(folder: Folder, file: File) -> tuple[int, float]:
    rate = proxy_fps(folder, file)
    step = max(1, round(rate / TARGET_FPS))
    return step, rate / step


def _second_moves(
    frames: Frames, tracks: list[Track], fps: float, second: int
) -> list[MotionStep]:
    return second_steps(_rates(tracks, fps, max(frames.shape[1:])), second)


def _readable_features(path: Path) -> Features | None:
    try:
        return Features.load(path) if path.exists() else None
    except UserError:
        return None


def _whole_seconds(frames: Frames, fps: float) -> int:
    return int(len(frames) / fps + 0.01)  # The last one can miss a hair.


def _seconds(chunks: Iterable[Frames], fps: float) -> Iterator[Frames]:
    for number, frames in enumerate(chunks):
        whole = _whole_seconds(frames, fps)
        if number == 0 and whole == 0:
            yield frames
        for second in range(whole):
            yield frames[round(second * fps) : round((second + 1) * fps)]
        if whole < CHUNK_SECONDS:  # Files can state a wrong duration, so it isn't used.
            return


def _grey_chunks(proxy: Path, file: File, step: int, first: int) -> Iterator[Frames]:
    size = _size_within(file, LONG_EDGE)
    for start in count(first, CHUNK_SECONDS):
        part = _chunk_of(proxy, start)
        data = run_tool("ffmpeg", *part, "-vf", _grey_filters(size, step), *RAW_GREY)
        yield np.frombuffer(data, np.uint8).reshape(-1, *size[::-1])


def _grey_chunks_with_pictures(
    proxy: Path,
    file: File,
    step: int,
    fps: float,
    scratch: Path,
    pictures: list[Frames],
) -> Iterator[Frames]:
    grey, coloured = _size_within(file, LONG_EDGE), _picture_size(file)
    filters = (
        f"split[a][b];[a]{_grey_filters(grey, step)}[grey];"
        f"[b]{_picture_filters(coloured, eof_action='pass')}[pictures]"
    )
    # ffmpeg 8 fails when one of two outputs gets no picture, as in a last part of under
    # a second. So it passes the picture of that second too, and it is left out here.
    for start in count(0, CHUNK_SECONDS):
        pictures_file = scratch / f"{file.id}-{start}.rgb"
        data = run_tool(
            "ffmpeg",
            *_chunk_of(proxy, start),
            *("-filter_complex", filters),
            *("-map", "[pictures]", *RAW_PICTURES, pictures_file),
            # Otherwise ffmpeg repeats a frame of some clips under 15 fps after 60 seconds.
            *("-map", "[grey]", "-fps_mode", "passthrough", *RAW_GREY),
            also_writes=pictures_file,
        )
        frames = np.frombuffer(data, np.uint8).reshape(-1, *grey[::-1])
        whole = _whole_seconds(frames, fps)
        pictures.extend(_kept_on_disk(pictures_file, coloured)[:whole])
        yield frames


def _kept_on_disk(pictures: Path, size: tuple[int, int]) -> Frames:
    shape = (-1, *size[::-1], 3)
    # An empty file can't be mapped.
    if not pictures.stat().st_size:
        return np.empty(0, np.uint8).reshape(0, *shape[1:])
    return np.memmap(pictures, np.uint8, "r").reshape(shape)


def pictures_per_second(proxy: Path, file: File) -> Iterator[Frames]:
    size = _picture_size(file)
    for start in count(0, CHUNK_SECONDS):
        part = _chunk_of(proxy, start)
        data = run_tool("ffmpeg", *part, "-vf", _picture_filters(size), *RAW_PICTURES)
        pictures = np.frombuffer(data, np.uint8).reshape(-1, *size[::-1], 3)
        yield from pictures
        if len(pictures) < CHUNK_SECONDS:
            return


def _size_within(file: File, edge: int) -> tuple[int, int]:
    assert file.video
    return fit(file.video.width, file.video.height, edge)


def _grey_filters(size: tuple[int, int], step: int) -> str:
    return f"framestep={step},scale={size[0]}:{size[1]}:flags=area"


def _picture_filters(size: tuple[int, int], eof_action: str = "round") -> str:
    return (
        f"fps=1:round=down:eof_action={eof_action},scale={size[0]}:{size[1]}:flags=area"
    )


def _chunk_of(proxy: Path, start: int) -> list[str | Path]:
    return ["-ss", str(start), "-t", str(CHUNK_SECONDS), "-i", proxy]


def clip_motion(
    folder: Folder, clip: str, start: Seconds, end: Seconds | None, with_steps: bool
) -> MotionReport:
    files = {file.clip: file for file in clips(folder)}
    if clip not in files:
        raise UserError(f"{clip} isn't a clip. Fix: {clip_fix(files)}")
    file = files[clip]
    video = moving_video(file)
    features = clip_features(folder, file)
    length = min(video.duration, features.length)
    start, end = clamp_range(start, end, length, "no motion", clip)
    return motion_report(
        clip,
        features.steps,
        features.subjects,
        folder_settings(folder).motion,
        start,
        end,
        with_steps,
    )
