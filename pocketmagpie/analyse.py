from collections.abc import Iterator
from itertools import count, pairwise
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie.colour import Tone, measure_tone
from pocketmagpie.framing import Subject, find_subjects
from pocketmagpie.outings import Outing, outing_folder
from pocketmagpie.presets import fit
from pocketmagpie.proxies import clips, proxy_fps, proxy_path, ready_proxy
from pocketmagpie.scan import File
from pocketmagpie.state import Folder, State, Step, UserError
from pocketmagpie.tools import ToolError, run_tool

Frames = NDArray[np.uint8]
Seconds = float

MEASURING_VERSION = 5
TARGET_FPS = 10
LONG_EDGE = 320
SUBJECT_EDGE = 640  # Small people are missed in smaller pictures.
CHUNK_SECONDS = 60
WINDOW_SECONDS = 4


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


class Features(State):
    seconds: list[Scores] = Field(min_length=1)
    length: Seconds
    subjects: list[list[Subject]]
    tones: list[Tone]


class Shot(State):
    id: str
    file: str
    in_: Seconds = Field(alias="in")
    out: Seconds
    scores: Scores
    total: float


class Shots(State):
    shots: list[Shot]
    lengths: dict[str, Seconds]
    subjects: dict[str, list[list[Subject]]] = Field(default_factory=dict)
    tones: dict[str, list[Tone]] = Field(default_factory=dict)


def load_shots(folder: Folder, outing: Outing) -> Shots:
    path = outing_folder(folder, outing) / "shots.json"
    if not path.exists():
        raise UserError(f"The shots are missing. Fix: pmag analyse {outing.id}")
    return Shots.load(path)


def analyse_step(folder: Folder, outing: Outing) -> Step:
    def inputs() -> dict[str, str]:
        files = clips(folder, outing)
        return {str(file.clip): _features_path(folder, file).stem for file in files}

    return Step("analyse", outing_folder(folder, outing) / "stamps", inputs)


def analyse(folder: Folder, outing: Outing) -> Shots:
    def work() -> tuple[Shots, list[Path]]:
        measured = [
            (file, clip_features(folder, file)) for file in clips(folder, outing)
        ]
        found = [shot for each in measured for shot in best_windows(*each)]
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
        path = outing_folder(folder, outing) / "shots.json"
        shots.save(path)
        return shots, [path]

    return analyse_step(folder, outing).run(work)


def best_windows(file: File, features: Features) -> list[Shot]:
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
    return [
        Shot(
            id=f"{file.clip}_w{number:02}",
            file=file.id,
            **{"in": start},
            out=round(duration, 3)
            if len(seconds) == 1 and duration < 1
            else start + length,
            scores=scores,
            total=scores.total,
        )
        for number, (start, scores) in enumerate(chosen, 1)
    ]


def measure(frames: Frames, fps: float) -> Scores:
    size = max(frames.shape[1:])
    light = frames / 255
    clipped = np.mean((frames < 4) | (frames > 251))
    exposure = (1 - abs(light.mean() - 0.45) / 0.55) * (1 - clipped)
    detail = np.mean([cv2.Laplacian(frame, cv2.CV_64F).var() for frame in frames])
    speeds = [_shift(a, b) * fps / size for a, b in pairwise(frames)]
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


def _shift(before: Frames, after: Frames) -> NDArray[np.float64]:
    points = cv2.goodFeaturesToTrack(before, 200, 0.01, 8)
    if points is None:
        return np.zeros(2)
    moved, found, _ = cv2.calcOpticalFlowPyrLK(before, after, points, None)
    kept = found.ravel() == 1
    if not kept.any():
        return np.zeros(2)
    return np.asarray(np.median((moved - points)[kept], axis=0).ravel())


def _average(seconds: list[Scores]) -> Scores:
    names = Scores.model_fields
    return Scores(
        **{
            n: round(sum(getattr(s, n) for s in seconds) / len(seconds), 3)
            for n in names
        }
    )


def _features_path(folder: Folder, file: File) -> Path:
    name = f"{proxy_path(folder, file).stem}-{MEASURING_VERSION}.json"
    return folder.state / "cache/features" / name


def clip_features(folder: Folder, file: File) -> Features:
    path = _features_path(folder, file)
    if path.exists():
        return Features.load(path)
    proxy = ready_proxy(folder, file)
    rate = proxy_fps(folder, file)
    step = max(1, round(rate / TARGET_FPS))
    fps = rate / step
    try:
        seconds = [measure(frames, fps) for frames in _seconds(proxy, file, step, fps)]
        seen = [(find_subjects(p), measure_tone(p)) for p in _pictures(proxy, file)]
        show = ["-select_streams", "v:0", "-show_entries", "stream=duration"]
        length = float(run_tool("ffprobe", *show, "-of", "csv=p=0", proxy))
    except ToolError as error:
        raise UserError(
            f"The proxy of {file.clip} is damaged ({error}). Fix: delete {proxy}, "
            "then: pmag proxies"
        ) from None
    subjects, tones = [each[0] for each in seen], [each[1] for each in seen]
    features = Features(seconds=seconds, length=length, subjects=subjects, tones=tones)
    features.save(path)
    return features


def _seconds(proxy: Path, file: File, step: int, fps: float) -> Iterator[Frames]:
    assert file.video
    width, height = fit(file.video.width, file.video.height, LONG_EDGE)
    small = f"framestep={step},scale={width}:{height}:flags=area"
    raw = ["-vf", small, "-pix_fmt", "gray", "-f", "rawvideo"]
    for start in count(0, CHUNK_SECONDS):
        part = ["-ss", str(start), "-t", str(CHUNK_SECONDS)]
        data = run_tool("ffmpeg", *part, "-i", proxy, *raw)
        frames = np.frombuffer(data, np.uint8).reshape(-1, height, width)
        whole = int(len(frames) / fps + 0.01)  # The last one can miss a hair.
        if start == 0 and whole == 0:
            yield frames
        for second in range(whole):
            yield frames[round(second * fps) : round((second + 1) * fps)]
        if whole < CHUNK_SECONDS:  # Files can state a wrong duration, so it isn't used.
            return


def _pictures(proxy: Path, file: File) -> Iterator[Frames]:
    assert file.video
    width, height = fit(file.video.width, file.video.height, SUBJECT_EDGE)
    small = f"fps=1:round=down,scale={width}:{height}:flags=area"
    raw = ["-vf", small, "-pix_fmt", "rgb24", "-f", "rawvideo"]
    for start in count(0, CHUNK_SECONDS):
        part = ["-ss", str(start), "-t", str(CHUNK_SECONDS)]
        data = run_tool("ffmpeg", *part, "-i", proxy, *raw)
        pictures = np.frombuffer(data, np.uint8).reshape(-1, height, width, 3)
        yield from pictures
        if len(pictures) < CHUNK_SECONDS:
            return
