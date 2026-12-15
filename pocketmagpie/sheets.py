"""Contact sheets: one picture with a numbered thumbnail of every shot."""

import math
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie.analyse import load_shots
from pocketmagpie.assemble import load_revision
from pocketmagpie.outings import Outing, outing_folder
from pocketmagpie.proxies import clips, ready_proxy
from pocketmagpie.render import render
from pocketmagpie.state import Folder, UserError, replace_file
from pocketmagpie.tools import run_tool

SIZE = 1200  # Pixels. Claude pays for every pixel, and can't use many more.
CAPTION = 20  # Pixels above each thumbnail.

Picture = NDArray[np.uint8]


def contact_sheet(folder: Folder, outing: Outing, *, top: int, draft: bool) -> Path:
    """Show the best shots, or the shots of the current draft in their order."""
    moments: list[tuple[Path, float, str]] = []
    if draft:
        [video, *_] = render(folder, outing, final=False).files
        time = 0.0
        for clip in load_revision(folder, outing).clips:
            length = clip.out - clip.in_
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
    replace_file(path, cv2.imencode(".jpg", _sheet(moments))[1].tobytes())
    return path


def _sheet(moments: list[tuple[Path, float, str]]) -> Picture:
    columns = math.ceil(math.sqrt(len(moments)))
    rows = math.ceil(len(moments) / columns)
    cell = SIZE // columns
    sheet = np.zeros((rows * cell, SIZE, 3), np.uint8)
    for place, (video, time, caption) in enumerate(moments):
        y, x = (index * cell for index in divmod(place, columns))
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
        space = cell - CAPTION
        sheet[y + CAPTION : y + cell, x : x + space] = _thumbnail(video, time, space)
    return sheet


def _thumbnail(video: Path, time: float, size: int) -> Picture:
    """The picture at this time, in the middle of a black square."""
    fit = f"scale={size}:{size}:force_original_aspect_ratio=decrease"
    fit += f",pad={size}:{size}:(ow-iw)/2:(oh-ih)/2"
    show = ["-frames:v", "1", "-vf", fit, "-pix_fmt", "bgr24", "-f", "rawvideo"]
    raw = run_tool("ffmpeg", "-ss", f"{time:.6f}", "-i", video, *show)
    if not raw:  # The time is after the last frame of a very short clip.
        raw = run_tool("ffmpeg", "-i", video, *show)
    return np.frombuffer(raw, np.uint8).reshape(size, size, 3)
