from enum import StrEnum
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray
from pydantic import Field

from pocketmagpie import timing
from pocketmagpie.assemble import Clip, Revision, begin, load_revision, reel_starts
from pocketmagpie.compose import shot_spans
from pocketmagpie.cutouts import (
    Of,
    Point,
    SavedCutouts,
    exact_box,
    first_frame_from,
    frame_at_or_before,
    frame_shown,
    load_saved,
    picture_frame,
    proxy_rate,
    rounded,
    saved_cutouts,
)
from pocketmagpie.edit import clip_numbered
from pocketmagpie.effects.shape import POSITION
from pocketmagpie.fits import runs
from pocketmagpie.framing import Box, view
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips
from pocketmagpie.render import PlannedSize, followed, planned_sizes
from pocketmagpie.sam import Guess
from pocketmagpie.scan import File, Video, moving_video
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at

POSITION_DIGITS = 4
SAME_CORNER = 1e-6
NOTE = (
    "Formats crop differently, and one effects list serves every format: set the "
    "project to one format (pmag set formats=...), then paste its own keys and render."
)

Positions = NDArray[np.float64]
Span = tuple[Seconds, Seconds]


class Anchor(StrEnum):
    middle = "middle"
    top = "top"
    bottom = "bottom"
    left = "left"
    right = "right"


ANCHORS: dict[Anchor, tuple[float, float]] = {
    Anchor.middle: (0.5, 0.5),
    Anchor.top: (0.5, 0),
    Anchor.bottom: (0.5, 1),
    Anchor.left: (0, 0.5),
    Anchor.right: (1, 0.5),
}


class Tracking(NamedTuple):
    of: Of
    at: Point | None
    guess: Guess
    anchor: Anchor
    offset: Point
    smooth: Seconds
    tolerance: float


class Value(State):
    at: Seconds
    value: float


class FormatKeys(State):
    x: list[Value]
    y: list[Value]
    outside: list[Span]


class ObjectKeys(State):
    shot: int
    clip: str
    from_: Seconds = Field(alias="from")
    to: Seconds
    empty_share: float
    formats: dict[str, FormatKeys]
    note: str = NOTE


class _Shot(NamedTuple):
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


def parse_offset(text: str) -> Point:
    try:
        x, y = (float(part) for part in text.split(","))
    except ValueError:
        raise _not_an_offset(text) from None
    if not (-1 <= x <= 1 and -1 <= y <= 1):
        raise _not_an_offset(text)
    return x, y


def _not_an_offset(text: str) -> UserError:
    return UserError(
        f"--offset {text} is not a shift. Fix: give two parts of the frame from -1 "
        "to 1, right and down, such as 0.1,-0.15"
    )


def _shot(folder: Folder, cut: Revision, number: int) -> _Shot:
    clip = clip_numbered(cut.clips, number)
    starts = reel_starts(cut.clips)[number - 1][1]
    file = next((each for each in clips(folder) if each.id == clip.file), None)
    if file is None:
        raise UserError(f"The file of shot {number} is gone. Fix: pmag assemble")
    return _Shot(number, clip, file, moving_video(file), starts)


def _refuse_unfollowed(shot: _Shot) -> None:
    moving = (
        ("has moves", shot.clip.moves, "moves"),
        ("is steadied", shot.clip.steady is not None, "steady"),
    )
    for how, found, setting in moving:
        if found:
            raise UserError(
                f"Shot {shot.number} {how}, which moves the picture in a way the keys "
                f"don't follow. Fix: build the shot without {setting} (pmag build)"
            )


def _span(shot: _Shot, from_: Seconds | None, to: Seconds | None, fps: float) -> Span:
    start = shot.starts if from_ is None else from_
    end = shot.ends if to is None else to
    half_frame = 0.5 / fps
    inside = shot.starts - half_frame <= start < end <= shot.ends + half_frame
    if not inside:
        raise UserError(
            f"{start:g} to {end:g} s is not inside shot {shot.number}, which runs "
            f"from {shot.starts:g} to {shot.ends:g} s of the reel. Fix: change --from "
            "or --to"
        )
    return max(start, shot.starts), min(end, shot.ends)


def _clip_range(shot: _Shot, span: Span, rate: float, fps: float) -> Span:
    if shot.clip.freeze:
        first = picture_frame(0, shot.first_picture, rate, fps)
        return rounded(first / rate), rounded((first + 1) / rate)
    low, high = sorted(shot.due(edge - shot.starts) for edge in span)
    first = frame_at_or_before(low, rate)
    stop = max(first_frame_from(high, rate), first + 1)
    return rounded(first / rate), rounded(stop / rate)


def _shown_number(shot: _Shot, cut: SavedCutouts, slot: int, fps: float) -> int:
    seek = shot.first_picture
    if shot.clip.freeze:
        shown = picture_frame(0, seek, cut.fps, fps)
    else:
        shown = frame_shown(seek, shot.due((slot + 0.5) / fps), cut.fps)
    number = shown - round(cut.start * cut.fps)
    return min(max(0, number), len(cut.present) - 1)


def _part(cut: Revision, shot: _Shot, planned: PlannedSize, fps: float) -> Box:
    clip = shot.clip
    crop = clip.crops.get(planned.format)
    shape = planned.width / planned.height
    part = view(shot.video, shape, clip.subject, crop, planned.mode)
    path = followed(clip, shot.file, shape, crop, planned.mode, cut)
    if not path:
        return part
    if any(
        abs(each.left - path[0].left) > SAME_CORNER
        or abs(each.top - path[0].top) > SAME_CORNER
        for each in path
    ):
        raise UserError(
            f"Shot {shot.number} follows its subject in {planned.format}, which moves "
            "the picture in a way the keys don't follow. Fix: turn it off with pmag "
            "set framing.follow=false, or place the crop with pmag edit crop"
        )
    return path[0].left, path[0].top, part[2], part[3]


def _in_frame(
    anchors: Positions, shot: _Shot, part: Box, frame: tuple[int, int]
) -> Positions:
    across, down = shot_spans(shot.file, part, frame)
    left, top, wide, high = part
    corner = np.array([across.start, down.start])
    size = np.array([across.stop - across.start, down.stop - down.start])
    inside = (anchors - (left, top)) / (wide, high)
    return np.asarray((corner + inside * size) / frame, np.float64)


def _anchor_in_clip(cut: SavedCutouts, number: int, anchor: Anchor) -> Point:
    if not cut.present[number]:
        return np.nan, np.nan
    left, top, wide, high = exact_box(cut.matte(number) > 0)
    across, down = ANCHORS[anchor]
    return left + wide * across, top + high * down


def _filled(anchors: Positions) -> Positions:
    known = np.flatnonzero(~np.isnan(anchors[:, 0]))
    if not len(known):
        raise UserError(
            "No frame of this span has a cut-out. Fix: change --from or --to, or "
            "cut out another point"
        )
    frames = np.arange(len(anchors))
    return np.column_stack(
        [np.interp(frames, known, anchors[known, axis]) for axis in (0, 1)]
    )


def _smoothed(positions: Positions, reach: int) -> Positions:
    last = len(positions) - 1
    reaches = (min(reach, at, last - at) for at in range(len(positions)))
    means = [
        positions[at - r : at + r + 1].mean(axis=0) for at, r in enumerate(reaches)
    ]
    return np.asarray(means, np.float64)


def _thinned(positions: Positions, tolerance: float) -> list[int]:
    kept = {0, len(positions) - 1}
    pieces = [(0, len(positions) - 1)]
    while pieces:
        first, last = pieces.pop()
        if last - first < 2:
            continue
        along = np.linspace(0, 1, last - first + 1)[:, None]
        line = positions[first] + (positions[last] - positions[first]) * along
        off = np.abs(positions[first : last + 1] - line).max(axis=1)
        worst = int(off.argmax())
        if off[worst] > tolerance:
            kept.add(first + worst)
            pieces += [(first, first + worst), (first + worst, last)]
    return sorted(kept)


def _rendered_frames(start: Seconds, end: Seconds, fps: float) -> range:
    return range(frame_at(start, fps), frame_at(end, fps))


def _time_in_span(frame: int, fps: float, span: Span) -> Seconds:
    start, end = (rounded(edge) for edge in span)
    return min(max(rounded(frame / fps), start), end)


def _outside(points: Positions, frames: range, fps: float, span: Span) -> list[Span]:
    off = ((points < 0) | (points > 1)).any(axis=1)
    return [
        (
            _time_in_span(frames.start + first, fps, span),
            _time_in_span(frames.start + last + 1, fps, span),
        )
        for first, last in runs(off)
    ]


def _keys_of_format(
    shot: _Shot,
    cuts: SavedCutouts,
    part: Box,
    frame: tuple[int, int],
    span: Span,
    fps: float,
    tracking: Tracking,
) -> FormatKeys:
    frames = _rendered_frames(*span, fps)
    if not frames:
        raise UserError(
            f"{span[0]:g} to {span[1]:g} s is shorter than one frame. Fix: change "
            "--from or --to"
        )
    first_of_shot = frame_at(shot.starts, fps)
    anchors = np.array(
        [
            _anchor_in_clip(
                cuts,
                _shown_number(shot, cuts, number - first_of_shot, fps),
                tracking.anchor,
            )
            for number in frames
        ]
    )
    shown = _in_frame(_filled(anchors), shot, part, frame)
    smooth = _smoothed(shown, int(tracking.smooth * fps / 2))
    shifted = (smooth + tracking.offset).round(POSITION_DIGITS)
    placed = np.clip(shifted, POSITION.low, POSITION.high)
    kept = _thinned(placed, tracking.tolerance)
    x, y = (
        [
            Value(
                at=_time_in_span(frames.start + at, fps, span),
                value=float(placed[at, axis]),
            )
            for at in kept
        ]
        for axis in (0, 1)
    )
    return FormatKeys(x=x, y=y, outside=_outside(shifted, frames, fps, span))


def object_keys(
    folder: Folder,
    number: int,
    from_: Seconds | None,
    to: Seconds | None,
    tracking: Tracking,
) -> ObjectKeys:
    cut = load_revision(folder)
    shot = _shot(folder, cut, number)
    _refuse_unfollowed(shot)
    found = presets(folder)
    default_fps = found.defaults.fps
    span = _span(shot, from_, to, default_fps)
    framed = [
        (planned, _part(cut, shot, planned, found.formats[planned.format].fps))
        for planned in planned_sizes(folder, final=True)
    ]
    assert shot.file.clip
    rate = proxy_rate(folder, shot.file.clip)
    start, end = _clip_range(shot, span, rate, default_fps)
    saved = saved_cutouts(
        folder,
        shot.file.clip,
        start,
        end,
        tracking.of,
        tracking.at,
        tracking.guess,
        afterwards="run this again",
    )
    cuts = load_saved(saved)
    formats = {
        planned.format: _keys_of_format(
            shot,
            cuts,
            part,
            (planned.width, planned.height),
            span,
            found.formats[planned.format].fps,
            tracking,
        )
        for planned, part in framed
    }
    return ObjectKeys.model_validate(
        {
            "shot": shot.number,
            "clip": shot.file.clip,
            "from": rounded(span[0]),
            "to": rounded(span[1]),
            "empty_share": round(1 - float(cuts.present.mean()), 3),
            "formats": formats,
        }
    )
