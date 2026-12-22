from bisect import bisect_right
from functools import cache
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import timing
from pocketmagpie.assemble import Clip, Revision, begin, reel_starts
from pocketmagpie.compose import Surround, shot_spans
from pocketmagpie.cutouts import (
    SavedCutouts,
    cut_out_hash,
    frame_shown,
    load_saved,
    picture_frame,
    rounded,
)
from pocketmagpie.effects.base import ObjectInShot
from pocketmagpie.framing import Box, Mode, view
from pocketmagpie.pointed import PointedObject
from pocketmagpie.proxies import clips
from pocketmagpie.scan import File, Video, moving_video
from pocketmagpie.state import Folder, Seconds, UserError, frame_at
from pocketmagpie.timing import FollowPath
from pocketmagpie.zones import Filmed, cut_out_of_shot

SAME_CORNER = 1e-6

Positions = NDArray[np.float64]


class Shot(NamedTuple):
    number: int
    clip: Clip
    file: File
    video: Video
    starts: Seconds

    @property
    def ends(self) -> Seconds:
        return self.starts + self.clip.length

    @property
    def first_picture(self) -> Seconds:
        return begin(self.clip.in_, self.video)

    def due(self, shot_time: Seconds) -> Seconds:
        played = timing.clip_time(self.clip.speed, shot_time)
        if self.clip.reverse:
            played = self.clip.out - self.clip.in_ - played
        return self.first_picture + played


def shot_numbered(folder: Folder, cut: Revision, number: int) -> Shot:
    clip = cut.clips[number - 1]
    starts = reel_starts(cut.clips)[number - 1][1]
    file = next((each for each in clips(folder) if each.id == clip.file), None)
    if file is None:
        raise UserError(f"The file of shot {number} is gone. Fix: pmag assemble")
    return Shot(number, clip, file, moving_video(file), starts)


def shot_shown_at(folder: Folder, cut: Revision, at: Seconds, fps: float) -> Shot:
    firsts = [frame_at(starts, fps) for _, starts in reel_starts(cut.clips)]
    return shot_numbered(folder, cut, bisect_right(firsts, frame_at(at, fps)))


def refuse_past_shot(shot: Shot, from_: Seconds, to: Seconds, fps: float) -> None:
    if frame_at(to, fps) > frame_at(shot.ends, fps):
        raise UserError(
            f"{from_:g} to {to:g} s runs past shot {shot.number}, which runs from "
            f"{rounded(shot.starts):g} to {rounded(shot.ends):g} s of the reel, and "
            "the line follows one object of one shot. Fix: give times inside "
            f"{from_:g} to {rounded(shot.ends):g} s, and trace the next shot on its own"
        )


def refuse_unfollowed(shot: Shot, unfollowed: str) -> None:
    moving = (
        ("has moves", shot.clip.moves, "moves"),
        ("is steadied", shot.clip.steady is not None, "steady"),
    )
    for how, found, setting in moving:
        if found:
            raise UserError(
                f"Shot {shot.number} {how}, which moves the picture in a way "
                f"{unfollowed}. Fix: build the shot without {setting} (pmag build)"
            )


def visible_part(
    shot: Shot,
    format_name: str,
    size: tuple[int, int],
    mode: Mode,
    path: FollowPath,
    unfollowed: str,
) -> Box:
    clip = shot.clip
    crop = clip.crops.get(format_name)
    part = view(shot.video, size[0] / size[1], clip.subject, crop, mode)
    if not path:
        return part
    if any(
        abs(each.left - path[0].left) > SAME_CORNER
        or abs(each.top - path[0].top) > SAME_CORNER
        for each in path
    ):
        raise UserError(
            f"Shot {shot.number} follows its subject in {format_name}, which moves "
            f"the picture in a way {unfollowed}. Fix: turn it off with pmag "
            "set framing.follow=false, or place the crop with pmag edit crop"
        )
    return path[0].left, path[0].top, part[2], part[3]


def shown_number(shot: Shot, cut: SavedCutouts, slot: int, fps: float) -> int:
    seek = shot.first_picture
    if shot.clip.freeze:
        shown = picture_frame(0, seek, cut.fps, fps)
    else:
        shown = frame_shown(seek, shot.due((slot + 0.5) / fps), cut.fps)
    return cut.number_of(shown)


def in_frame(
    anchors: Positions,
    shot: Shot,
    part: Box,
    frame: tuple[int, int],
    surround: Surround,
) -> Positions:
    across, down = shot_spans(shot.file, part, frame, surround)
    left, top, wide, high = part
    corner = np.array([across.start, down.start])
    size = np.array([across.stop - across.start, down.stop - down.start])
    inside = (anchors - (left, top)) / (wide, high)
    return np.asarray((corner + inside * size) / frame, np.float64)


def _cropped(matte: NDArray[np.uint8], part: Box) -> NDArray[np.uint8]:
    rows, columns = matte.shape
    left, top, wide, high = (
        edge * side
        for edge, side in zip(part, (columns, rows, columns, rows), strict=True)
    )
    size = max(1, round(wide)), max(1, round(high))
    across, down = wide / size[0], high / size[1]
    from_cropped = np.array(
        [[across, 0, left + across / 2 - 0.5], [0, down, top + down / 2 - 0.5]]
    )
    cropped = cv2.warpAffine(
        matte,
        from_cropped,
        size,
        flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return np.asarray(cropped, np.uint8)


def object_in_shot(
    folder: Folder,
    shot: Shot,
    pointed: PointedObject,
    part: Box,
    frame: tuple[int, int],
    surround: Surround,
    fps: float,
) -> ObjectInShot:
    saved = cut_out_of_shot(Filmed.of(folder, shot.file, shot.clip), pointed)
    left, top, wide, high = part
    corners = np.array([[left, top], [left + wide, top + high]])
    shown = in_frame(corners, shot, part, frame, surround) * frame
    (x, y), (right, bottom) = shown.tolist()
    region = x, y, right - x, bottom - y

    @cache
    def loaded() -> SavedCutouts:
        return load_saved(saved)

    def matte(reel_frame: int) -> NDArray[np.uint8] | None:
        cuts = loaded()
        slot = reel_frame - frame_at(shot.starts, fps)
        number = shown_number(shot, cuts, slot, fps)
        if not cuts.present[number]:
            return None
        return _cropped(cuts.matte(number), part)

    made_from = [
        cut_out_hash(saved),
        part,
        region,
        shot.clip.model_dump(
            mode="json", include={"in_", "out", "speed", "reverse", "freeze"}
        ),
        (shot.first_picture, shot.starts, frame, fps),
    ]
    return ObjectInShot(made_from, region, matte)
