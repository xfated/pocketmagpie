from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import plates
from pocketmagpie.cutouts import (
    Target,
    clip_file,
    frame_at_or_before,
    grown_matte,
    load_saved,
    saved_cutouts,
    smooth_edged,
)
from pocketmagpie.pictures import keep_made
from pocketmagpie.proxies import proxy_fps
from pocketmagpie.render import footage_of
from pocketmagpie.scan import moving_video
from pocketmagpie.state import Folder, Seconds, UserError


def sticker_from_clip(
    folder: Folder, clip: str, at: Seconds, target: Target, name: str, grow: float
) -> Path:
    return keep_made(name, lambda: _sticker(folder, clip, at, target, grow))


def _sticker(
    folder: Folder, clip: str, at: Seconds, target: Target, grow: float
) -> bytes:
    file = clip_file(folder, clip)
    length = moving_video(file).duration
    if at >= length:
        raise UserError(
            f"There is no frame at {at:g} s. {clip} is {length:.2f} s long. "
            "Fix: change --at"
        )
    rate = proxy_fps(folder, file)
    frame = frame_at_or_before(at, rate)
    cut_out = saved_cutouts(
        folder,
        clip,
        frame / rate,
        (frame + 1) / rate,
        target,
        "choose an earlier --at",
        "run pmag pictures from-clip again",
    )
    shown = smooth_edged(grown_matte(load_saved(cut_out).matte(0), grow))
    if not shown.any():
        raise UserError(
            f"Nothing is left of the cut-out of {clip} at {at:g} s. Fix: give a "
            "larger --grow, or choose another --at"
        )
    return _png(plates.picture_at(footage_of(folder, file, True), rate, frame), shown)


def _png(rgb: NDArray[np.uint8], matte: NDArray[np.uint8]) -> bytes:
    height, width, _ = rgb.shape
    alpha = cv2.resize(matte, (width, height), interpolation=cv2.INTER_LINEAR)
    left, top, wide, high = cv2.boundingRect(alpha)
    columns, rows = slice(left, left + wide), slice(top, top + high)
    bgra = np.dstack([rgb[rows, columns, ::-1], alpha[rows, columns]])
    return cv2.imencode(".png", bgra)[1].tobytes()
