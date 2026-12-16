"""One picture of many numbered stills: of the shots, or of any part of a clip."""

import math
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import clip_features, load_shots
from pocketmagpie.assemble import load_revision
from pocketmagpie.outings import Outing, outing_folder
from pocketmagpie.proxies import clips, proxy_fps, ready_proxy
from pocketmagpie.render import render
from pocketmagpie.state import Folder, State, UserError, replace_file
from pocketmagpie.tools import run_tool

SIZE = 1200  # Pixels. Claude pays for every pixel, and can't use many more.
CAPTION = 20  # Pixels above each thumbnail.
GAP = 4  # Pixels between the stills of a clip.

Picture = NDArray[np.uint8]


class FrameSheet(State):
    """Where the stills are, their times, and what was measured in those seconds."""

    file: str
    length: float  # Of the clip.
    times: list[float]  # Of the stills, in the order of their numbers.
    seconds: list[dict[str, float]]


def frame_sheet(
    folder: Folder,
    outing: Outing,
    clip: str,
    *,
    start: float,
    end: float | None,
    count: int,
) -> FrameSheet:
    """Show stills of a clip, or of a part of it, spread evenly from end to end."""
    files = {file.clip: file for file in clips(folder, outing)}
    if clip not in files:
        raise UserError(f"{clip} isn't a clip of {outing.id}. Fix: pick one of "
                        f"{', '.join(map(str, files))}")  # fmt: skip
    file = files[clip]
    assert file.video
    proxy = ready_proxy(folder, file)
    features = clip_features(folder, file)
    fps = proxy_fps(folder, file)
    length = min(file.video.duration, features.length)
    end = length if end is None else min(end, length)
    # The frames that are on screen from `start` up to `end`, at least one.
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
    # About as high as wide, and no still wider than a third of the sheet.
    columns = max(3, math.ceil(math.sqrt(len(times) * height / width)))
    cell = SIZE // columns - GAP
    box = cell, round(cell * height / width)
    # Half a frame early, so that rounding doesn't skip to the next one.
    moments = [
        (proxy, max(0, (frame - 0.5) / fps), f"{time:.2f}s")
        for frame, time in zip(frames, times, strict=True)
    ]
    path = (
        outing_folder(folder, outing)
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
    return FrameSheet(file=str(path), length=length, times=times, seconds=seconds)


def contact_sheet(folder: Folder, outing: Outing, *, top: int, draft: bool) -> Path:
    """Show the best shots, or the shots of the current draft in their order."""
    moments: list[tuple[Path, float, str]] = []
    if draft:
        [video, *_] = render(folder, outing, final=False).files
        time = 0.0
        for clip in load_revision(folder, outing).clips:
            length = clip.length
            moments.append((Path(video), time + length / 2, f"{clip.shot} {time:.1f}s"))
            time += length
    else:
        files = {file.id: file for file in clips(folder, outing)}
        shots = load_shots(folder, outing).shots
        for shot in [shot for shot in shots if shot.file in files][:top]:
            proxy = ready_proxy(folder, files[shot.file])
            middle = (shot.in_ + shot.out) / 2
            moments.append((proxy, middle, f"{shot.id} {shot.total:.2f}"))
    if not moments:
        raise UserError("There are no shots to show. Fix: add clips to the outing.")
    path = (
        outing_folder(folder, outing) / "sheets" / f"{'draft' if draft else 'top'}.jpg"
    )
    columns = math.ceil(math.sqrt(len(moments)))
    side = SIZE // columns - CAPTION
    replace_file(path, _jpg(_sheet(moments, columns, (side, side))))
    return path


def _jpg(picture: Picture) -> bytes:
    """Only the pixels, so that no location goes with them."""
    return cv2.imencode(".jpg", picture)[1].tobytes()


def _sheet(
    moments: list[tuple[Path, float, str]], columns: int, box: tuple[int, int]
) -> Picture:
    """A grid as wide as `SIZE`, with each picture in a box of this width and height."""
    width, height = box
    cell = SIZE // columns
    rows = math.ceil(len(moments) / columns)
    sheet = np.zeros((rows * (CAPTION + height), SIZE, 3), np.uint8)
    for place, (video, time, caption) in enumerate(moments):
        row, column = divmod(place, columns)
        y, x = row * (CAPTION + height), column * cell
        cv2.putText(
            sheet,
            f"{place + 1}  {caption}",
            (x + 4, y + CAPTION - 5),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )
        sheet[y + CAPTION : y + CAPTION + height, x : x + width] = _thumbnail(
            video, time, box
        )
    return sheet


def _thumbnail(video: Path, time: float, size: tuple[int, int]) -> Picture:
    """The picture at this time, in the middle of a black box."""
    width, height = size
    fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease"
    fit += f",pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    show = ["-frames:v", "1", "-vf", fit, "-pix_fmt", "bgr24", "-f", "rawvideo"]
    raw = run_tool("ffmpeg", "-ss", f"{time:.6f}", "-i", video, *show)
    if not raw:  # The time is after the last frame of a very short clip.
        raw = run_tool("ffmpeg", "-i", video, *show)
    return np.frombuffer(raw, np.uint8).reshape(height, width, 3)
