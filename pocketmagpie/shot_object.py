from bisect import bisect_right
from collections.abc import Callable
from functools import cache
from math import ceil, floor
from typing import NamedTuple

import cv2
import numpy as np
from numpy.typing import NDArray

from pocketmagpie import shape_follow, timing
from pocketmagpie.assemble import (
    Clip,
    Revision,
    begin,
    makes_pictures,
    reel_starts,
)
from pocketmagpie.collage import Cell
from pocketmagpie.compose import Surround, shot_spans
from pocketmagpie.cutouts import (
    ALONG_VERSION,
    SavedCutouts,
    cut_out_hash,
    frame_shown,
    load_along_the_picture,
    picture_frame,
    place_due,
    rounded,
)
from pocketmagpie.effects.base import ObjectInShot, Patch, Scenery
from pocketmagpie.framing import Box, Mode, view
from pocketmagpie.insets import Inset
from pocketmagpie.pointed import PointedObject
from pocketmagpie.proxies import clips, proxy_size, ready_proxy
from pocketmagpie.scan import File, Video, moving_video
from pocketmagpie.state import Folder, Seconds, UserError, frame_at
from pocketmagpie.timing import FollowPath
from pocketmagpie.zones import Filmed, Zone, cut_out_of_shot, window_of

SAME_CORNER = 1e-6

Positions = NDArray[np.float64]


class Shot(NamedTuple):
    number: int
    clip: Clip
    file: File
    video: Video
    starts: Seconds
    kind: str = "Shot"
    holds_its_pictures: bool = False

    def makes_pictures(self, fps: float) -> bool:
        return not self.holds_its_pictures and makes_pictures(self.clip, self.file, fps)

    @property
    def label(self) -> str:
        return f"{self.kind} {self.number}"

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

    def shown(self, shot_time: Seconds) -> Seconds:
        due = self.first_picture if self.clip.freeze else self.due(shot_time)
        return begin(due, self.video)


def clip_of_inset(inset: Inset) -> Clip:
    footage = timing.clip_time(inset.speed, inset.to - inset.from_)
    return Clip.model_validate(
        {
            "slot": 0,
            "shot": inset.shot,
            "file": inset.file,
            "in": inset.in_,
            "out": inset.in_ + footage,
            "speed": inset.speed,
            "freeze": inset.freeze,
            "reverse": inset.reverse,
            "why": "",
            "subject": inset.subject,
            "track": inset.track,
            "crops": inset.crops,
            "steady": inset.steady,
            "moves": inset.moves,
            "gamma": inset.gamma,
            "grade": inset.grade,
            "zones": inset.zones,
        }
    )


def clip_of_cell(cell: Cell, ends: Seconds) -> Clip:
    footage = timing.clip_time(cell.speed, ends - cell.lands)
    return Clip.model_validate(
        {
            "slot": 0,
            "shot": cell.shot,
            "file": cell.file,
            "in": cell.in_,
            "out": cell.in_ + footage,
            "speed": cell.speed,
            "freeze": cell.freeze,
            "why": "",
            "subject": cell.subject,
            "crops": cell.crops,
        }
    )


def shot_numbered(
    folder: Folder,
    cut: Revision,
    number: int,
    video_of: Callable[[File], Video] = moving_video,
) -> Shot:
    clip = cut.clips[number - 1]
    starts = reel_starts(cut.clips)[number - 1][1]
    return shot_of(folder, number, clip, starts, video_of=video_of)


def shot_of(
    folder: Folder,
    number: int,
    clip: Clip,
    starts: Seconds,
    kind: str = "Shot",
    video_of: Callable[[File], Video] = moving_video,
) -> Shot:
    file = next((each for each in clips(folder) if each.id == clip.file), None)
    if file is None:
        raise UserError(
            f"The file of {kind.lower()} {number} is gone. Fix: pmag assemble"
        )
    return Shot(number, clip, file, video_of(file), starts, kind)


def shot_shown_at(
    folder: Folder,
    cut: Revision,
    at: Seconds,
    fps: float,
    video_of: Callable[[File], Video] = moving_video,
) -> Shot:
    return shot_numbered(folder, cut, shot_number_at(cut, at, fps), video_of)


def shot_number_at(cut: Revision, at: Seconds, fps: float) -> int:
    firsts = [frame_at(starts, fps) for _, starts in reel_starts(cut.clips)]
    return bisect_right(firsts, frame_at(at, fps))


def refuse_past_shot(
    shot: Shot,
    from_: Seconds,
    to: Seconds,
    fps: float,
    why: str = "the line follows one object of one shot",
    then: str = "and trace the next shot on its own",
) -> None:
    if frame_at(to, fps) > frame_at(shot.ends, fps):
        raise UserError(
            f"{from_:g} to {to:g} s runs past shot {shot.number}, which runs from "
            f"{rounded(shot.starts):g} to {rounded(shot.ends):g} s of the reel, and "
            f"{why}. Fix: give times inside "
            f"{from_:g} to {rounded(shot.ends):g} s, {then}"
        )


def refuse_unfollowed(shot: Shot, unfollowed: str) -> None:
    moving = (
        ("has moves", shot.clip.moves, "moves"),
        ("is steadied", shot.clip.steady is not None, "steady"),
    )
    for how, found, setting in moving:
        if found:
            raise UserError(
                f"{shot.label} {how}, which moves the picture in a way "
                f"{unfollowed}. Fix: build the {shot.kind.lower()} without {setting} "
                "(pmag build)"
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
    return held(part, path, shot.label, format_name, unfollowed)


def held(
    part: Box, path: FollowPath, shown: str, format_name: str, unfollowed: str
) -> Box:
    if not path:
        return part
    if any(
        abs(each.left - path[0].left) > SAME_CORNER
        or abs(each.top - path[0].top) > SAME_CORNER
        for each in path
    ):
        raise UserError(
            f"{shown} follows its subject in {format_name}, which moves "
            f"the picture in a way {unfollowed}. Fix: turn it off with pmag "
            "set framing.follow=false, or place the crop with pmag edit crop"
        )
    return path[0].left, path[0].top, part[2], part[3]


def _shown_place(shot: Shot, rate: float, slot: int, fps: float) -> float:
    seek = shot.first_picture
    if shot.clip.freeze:
        return picture_frame(0, seek, rate, fps)
    if shot.makes_pictures(fps):
        return place_due(shot.due(slot / fps), rate)
    start, end = sorted(shot.due(edge / fps) for edge in (slot, slot + 1))
    return frame_shown(seek, timing.last_moment_shown(start, end, fps), rate)


def shown_place_in(shot: Shot, cut: SavedCutouts, slot: int, fps: float) -> float:
    return cut.number_of(_shown_place(shot, cut.fps, slot, fps))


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
    filmed = Filmed.of(folder, shot.file, shot.clip)
    saved = cut_out_of_shot(filmed, pointed, fps)
    region = _region(shot, part, frame, surround)

    @cache
    def loaded() -> SavedCutouts:
        return load_along_the_picture(saved, ready_proxy(folder, shot.file), shot.video)

    def matte(reel_frame: int) -> NDArray[np.uint8] | None:
        cuts = loaded()
        slot = reel_frame - frame_at(shot.starts, fps)
        number = shown_place_in(shot, cuts, slot, fps)
        if not cuts.present_at(number):
            return None
        return _cropped(cuts.matte(number), part)

    made_from = [
        ALONG_VERSION,
        cut_out_hash(saved),
        *_placed(shot, part, region, frame, fps),
        *_places_between(shot, _filmed_places(shot, filmed, fps), fps),
    ]
    return ObjectInShot(made_from, region, matte)


def _places_between(shot: Shot, places: list[float], fps: float) -> list[list[float]]:
    return [places] if shot.makes_pictures(fps) else []


def _filmed_places(shot: Shot, filmed: Filmed, fps: float) -> list[float]:
    slots = range(frame_at(shot.ends, fps) - frame_at(shot.starts, fps))
    return [
        min(_shown_place(shot, filmed.rate, slot, fps), filmed.last_frame)
        for slot in slots
    ]


def zone_in_shot(
    folder: Folder,
    shot: Shot,
    number: int,
    part: Box,
    frame: tuple[int, int],
    surround: Surround,
    fps: float,
) -> ObjectInShot:
    zone = _outlined_zone(shot, number)
    filmed = Filmed.of(folder, shot.file, shot.clip)
    first = frame_at(shot.starts, fps)
    frames = _filmed_places(shot, filmed, fps)
    shape = zone.shape and zone.shape.model_copy(update={"soft": 0})
    thing = zone.object and zone.object.model_copy(update={"soft": 0})
    window = window_of(filmed, shape, thing, frames, fps)
    region = _region(shot, part, frame, surround)
    loaded = cache(window.load)

    def matte(reel_frame: int) -> NDArray[np.uint8] | None:
        found = loaded().at(frames[reel_frame - first])
        return _cropped(found, part) if found.any() else None

    made_from = [
        *window.made_from,
        *_placed(shot, part, region, frame, fps),
        *_places_between(shot, frames, fps),
    ]
    return ObjectInShot(made_from, region, matte, zone.object is None)


def scenery_in_shot(
    folder: Folder,
    shot: Shot,
    patch: Patch | None,
    part: Box,
    frame: tuple[int, int],
    surround: Surround,
    start: Seconds,
    fps: float,
) -> Scenery:
    if shot.file.kind == "photo" or shot.clip.freeze:
        return lambda reel_frame: np.eye(3)
    filmed = Filmed.of(folder, shot.file, shot.clip)
    first = frame_at(shot.starts, fps)
    frames = _filmed_places(shot, filmed, fps)
    whole_source = np.array([[0.0, 0.0], [1.0, 1.0]])
    low, high = in_frame(whole_source, shot, part, frame, surround) * frame
    followed_size = proxy_size(folder, shot.file)
    across, down = (high - low) / followed_size
    to_frame = np.array([[across, 0, low[0]], [0, down, low[1]], [0, 0, 1]])
    from_frame = np.linalg.inv(to_frame)
    inside = None
    if patch:
        left, top, right, bottom = patch
        corners = np.array(
            [[left, top], [right, top], [right, bottom], [left, bottom]], float
        )
        inside = shape_follow.moved(corners, from_frame)
    footage = shape_follow.Footage(
        ready_proxy(folder, shot.file),
        followed_size,
        filmed.rate,
        floor(min(frames)),
        min(ceil(max(frames)), filmed.last_frame),
    )
    perched = frames[frame_at(start, fps) - first]
    track = shape_follow.follow(
        folder.state / "cache/zones",
        footage,
        round(perched),
        inside,
    )
    since_perched = np.linalg.inv(track.matrix(perched))

    def moved(reel_frame: int) -> Positions:
        matrix = track.matrix(frames[reel_frame - first]) @ since_perched
        return np.asarray(to_frame @ matrix @ from_frame, np.float64)

    return moved


def _outlined_zone(shot: Shot, number: int) -> Zone:
    zones = shot.clip.zones
    if number > len(zones):
        raise UserError(
            f"Shot {shot.number} has {len(zones)} zones, so there is no zone {number}. "
            "Fix: give the number of one of its zones, see pmag edit zones"
        )
    if not zones[number - 1].windowed:
        picks = "picks by colour alone" if zones[number - 1].key else "has no part"
        raise UserError(
            f"Zone {number} of shot {shot.number} {picks}, which has no outline. "
            "Fix: give it a shape or an object, or trace another zone"
        )
    return zones[number - 1]


def _region(shot: Shot, part: Box, frame: tuple[int, int], surround: Surround) -> Box:
    left, top, wide, high = part
    corners = np.array([[left, top], [left + wide, top + high]])
    shown = in_frame(corners, shot, part, frame, surround) * frame
    (x, y), (right, bottom) = shown.tolist()
    return x, y, right - x, bottom - y


def _placed(
    shot: Shot, part: Box, region: Box, frame: tuple[int, int], fps: float
) -> list[object]:
    footage = {"in_", "out", "speed", "reverse", "freeze"}
    return [
        part,
        region,
        shot.clip.model_dump(mode="json", include=footage),
        (shot.first_picture, shot.starts, frame, fps),
    ]
