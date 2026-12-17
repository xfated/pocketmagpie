import math
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import clip_features, load_shots
from pocketmagpie.assemble import load_revision
from pocketmagpie.chat import share_sheet
from pocketmagpie.notes import clip_file
from pocketmagpie.presets import presets
from pocketmagpie.project import project_folder
from pocketmagpie.proxies import clips, proxy_fps, ready_proxy
from pocketmagpie.render import planned_sizes, render
from pocketmagpie.scan import File
from pocketmagpie.scenes import clip_scenes
from pocketmagpie.state import Folder, Seconds, State, UserError, replace_file
from pocketmagpie.tools import run_tool

SHEET_PIXELS = 1200  # Claude pays for every pixel, and can't use many more.
CAPTION_PIXELS = 20
GAP_PIXELS = 4
MAX_STILLS = 48

Picture = NDArray[np.uint8]


class FrameSheet(State):
    file: str
    length: float
    times: list[float]
    seconds: list[dict[str, float]]


def frame_sheet(
    folder: Folder,
    clip: str,
    *,
    start: float,
    end: float | None,
    count: int,
) -> FrameSheet:
    file = _clip_file(folder, clip)
    assert file.video
    proxy = ready_proxy(folder, file)
    features = clip_features(folder, file)
    fps = proxy_fps(folder, file)
    length = min(file.video.duration, features.length)
    end = length if end is None else min(end, length)
    first = math.floor(start * fps + 1e-3)
    if start > end or first >= math.ceil(length * fps - 1e-3):
        raise UserError(
            f"There is no picture from {start:g} to {end:g} s. {clip} is {length:.2f} s "
            "long. Fix: change --start or --end."
        )
    last = max(first, math.ceil(end * fps - 1e-3) - 1)
    frames = np.linspace(first, last, min(count, last - first + 1)).round()
    times = [round(float(frame) / fps, 3) for frame in frames]
    width, height = file.video.width, file.video.height
    columns = max(3, math.ceil(math.sqrt(len(times) * height / width)))
    cell = SHEET_PIXELS // columns - GAP_PIXELS
    box = cell, round(cell * height / width)
    moments = [
        (proxy, _moment(frame, fps), f"{time:.2f}s")
        for frame, time in zip(frames, times, strict=True)
    ]
    path = (
        project_folder(folder)
        / "sheets"
        / f"{clip}-{times[0]:.2f}-{times[-1]:.2f}-{len(times)}.jpg"
    )
    replace_file(path, _jpg(_sheet(moments, columns, box)))
    seconds = [
        {"second": n}
        | features.seconds[n].model_dump()
        | features.tones[n].model_dump(exclude_none=True)
        for n in range(int(first / fps), int(last / fps) + 1)
        if n < len(features.seconds) and n < len(features.tones)
    ]
    return FrameSheet(
        file=str(share_sheet(folder, path)), length=length, times=times, seconds=seconds
    )


class SceneSheet(State):
    clip: str
    length: Seconds
    file: str
    scenes: list[dict[str, int | float]]


def scene_sheet(folder: Folder, clip: str) -> SceneSheet:
    file = clip_file(folder, clip)
    if not file.video:
        raise UserError(f"{clip} is a photo. Fix: pick a video clip")
    proxy = ready_proxy(folder, file)
    fps = proxy_fps(folder, file)
    found = clip_scenes(folder, file)
    shown = found[:MAX_STILLS]
    width, height = file.video.width, file.video.height
    columns = max(3, math.ceil(math.sqrt(len(shown) * height / width)))
    cell = SHEET_PIXELS // columns - GAP_PIXELS
    box = cell, round(cell * height / width)
    moments = [
        (
            proxy,
            max(0, scene.still - 0.5 / fps),
            f"{scene.start:g}-{scene.end:g}s",
        )
        for scene in shown
    ]
    path = project_folder(folder) / "sheets" / f"{clip}-scenes.jpg"
    replace_file(path, _jpg(_sheet(moments, columns, box)))
    return SceneSheet(
        clip=clip,
        length=found[-1].end,
        file=str(share_sheet(folder, path)),
        scenes=[
            {"scene": number} | scene.model_dump()
            for number, scene in enumerate(shown, 1)
        ],
    )


def draft_sheet(
    folder: Folder, *, start: float, end: float | None, count: int
) -> FrameSheet:
    [video, *_] = render(folder, final=False).files
    [size, *_] = planned_sizes(folder, final=False)
    fps = presets(folder).formats[size.format].fps
    cut = load_revision(folder)
    total = round(sum(clip.length for clip in cut.clips) * fps) / fps
    end = total if end is None else min(end, total)
    first, last = math.floor(start * fps + 1e-3), math.ceil(end * fps - 1e-3) - 1
    if start > end or first > last:
        raise UserError(
            f"There is no picture from {start:g} to {end:g} s. The draft is {total:.2f} s "
            "long. Fix: change --start or --end."
        )
    frames = np.linspace(first, last, min(count, last - first + 1)).round()
    times = [round(float(frame) / fps, 3) for frame in frames]
    columns = max(3, math.ceil(math.sqrt(len(times) * size.height / size.width)))
    cell = SHEET_PIXELS // columns - GAP_PIXELS
    box = cell, round(cell * size.height / size.width)
    moments = [
        (Path(video), max(0, (frame - 0.5) / fps), f"{time:.2f}s")
        for frame, time in zip(frames, times, strict=True)
    ]
    path = (
        project_folder(folder)
        / "sheets"
        / f"draft-{times[0]:.2f}-{times[-1]:.2f}-{len(times)}.jpg"
    )
    replace_file(path, _jpg(_sheet(moments, columns, box)))
    return FrameSheet(
        file=str(share_sheet(folder, path)), length=total, times=times, seconds=[]
    )


def contact_sheet(folder: Folder, *, top: int, draft: bool) -> Path:
    moments: list[tuple[Path, float, str]] = []
    if draft:
        [video, *_] = render(folder, final=False).files
        time = 0.0
        for clip in load_revision(folder).clips:
            length = clip.length
            moments.append((Path(video), time + length / 2, f"{clip.shot} {time:.1f}s"))
            time += length
    else:
        files = {file.id: file for file in clips(folder)}
        shots = load_shots(folder).shots
        for shot in [shot for shot in shots if shot.file in files][:top]:
            proxy = ready_proxy(folder, files[shot.file])
            middle = (shot.in_ + shot.out) / 2
            moments.append((proxy, middle, f"{shot.id} {shot.total:.2f}"))
    if not moments:
        raise UserError("There are no shots to show. Fix: add clips to the project.")
    path = project_folder(folder) / "sheets" / f"{'draft' if draft else 'top'}.jpg"
    columns = math.ceil(math.sqrt(len(moments)))
    side = SHEET_PIXELS // columns - CAPTION_PIXELS
    replace_file(path, _jpg(_sheet(moments, columns, (side, side))))
    return share_sheet(folder, path)


def storyboard_sheet(
    folder: Folder, shots: list[tuple[str, Seconds, str]], path: Path
) -> Path:
    moments = []
    for clip, still, caption in shots:
        file = _clip_file(folder, clip)
        assert file.video
        proxy = ready_proxy(folder, file)
        fps = proxy_fps(folder, file)
        last = max(0, math.ceil(file.video.duration * fps - 1e-3) - 1)
        moments.append((proxy, _moment(min(round(still * fps), last), fps), caption))
    columns = max(3, math.ceil(math.sqrt(len(moments))))
    side = SHEET_PIXELS // columns - CAPTION_PIXELS
    replace_file(path, _jpg(_sheet(moments, columns, (side, side))))
    return share_sheet(folder, path)


def _clip_file(folder: Folder, clip: str) -> File:
    files = {file.clip: file for file in clips(folder)}
    if clip not in files:
        raise UserError(
            f"{clip} isn't a clip. Fix: pick one of {', '.join(map(str, files))}"
        )
    return files[clip]


def _moment(frame: float, fps: float) -> float:
    # Half a frame early, so that rounding doesn't skip to the next one.
    return max(0, (frame - 0.5) / fps)


def _jpg(picture: Picture) -> bytes:
    """Only the pixels, so that no location goes with them."""
    return cv2.imencode(".jpg", picture)[1].tobytes()


def _sheet(
    moments: list[tuple[Path, float, str]], columns: int, box: tuple[int, int]
) -> Picture:
    width, height = box
    cell = SHEET_PIXELS // columns
    rows = math.ceil(len(moments) / columns)
    sheet = np.zeros((rows * (CAPTION_PIXELS + height), SHEET_PIXELS, 3), np.uint8)
    for place, (video, time, caption) in enumerate(moments):
        row, column = divmod(place, columns)
        y, x = row * (CAPTION_PIXELS + height), column * cell
        cv2.putText(
            sheet,
            f"{place + 1}  {caption}",
            (x + 4, y + CAPTION_PIXELS - 5),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
        sheet[y + CAPTION_PIXELS : y + CAPTION_PIXELS + height, x : x + width] = (
            _thumbnail(video, time, box)
        )
    return sheet


def _thumbnail(video: Path, time: float, size: tuple[int, int]) -> Picture:
    width, height = size
    fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease"
    fit += f",pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    show = ["-frames:v", "1", "-vf", fit, "-pix_fmt", "bgr24", "-f", "rawvideo"]
    raw = run_tool("ffmpeg", "-ss", f"{time:.6f}", "-i", video, *show)
    if not raw:  # The time is after the last frame of a very short clip.
        raw = run_tool("ffmpeg", "-i", video, *show)
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)
