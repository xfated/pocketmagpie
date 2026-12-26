from enum import StrEnum
from typing import NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.assemble import Revision, load_revision, repeats_pictures
from pocketmagpie.compose import Surround, surround_for
from pocketmagpie.cutouts import (
    Point,
    SavedCutouts,
    Target,
    exact_box,
    first_frame_from,
    frame_at_or_before,
    held_picture,
    load_saved,
    proxy_rate,
    rounded,
    saved_cutouts,
    span_of_picture,
)
from pocketmagpie.edit import clip_numbered, inset_numbered
from pocketmagpie.effects.base import POSITION
from pocketmagpie.fits import runs
from pocketmagpie.framing import Box
from pocketmagpie.presets import presets
from pocketmagpie.render import PlannedSize, followed, planned_sizes
from pocketmagpie.shot_object import (
    Positions,
    Shot,
    clip_of_inset,
    in_frame,
    refuse_unfollowed,
    shot_numbered,
    shot_of,
    shown_place_in,
    visible_part,
)
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at

POSITION_DIGITS = 4
UNFOLLOWED = "the keys don't follow"
NOTE = (
    "Formats crop differently, and one effects list serves every format: set the "
    "project to one format (pmag set formats=...), then paste its own keys and render."
)

JUMPS = (
    "The clip has fewer pictures a second than the reel, so some are shown twice, and "
    "whatever follows the object jumps each time. Fix: give it a speed of 0.95 (with "
    "a keyed speed, its slowest key), which makes the pictures in between, and run this "
    "again. pmag makes none for a reversed shot, so play that forwards."
)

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
    target: Target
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
    shot: int | None = Field(default=None, exclude_if=lambda number: number is None)
    inset: int | None = Field(default=None, exclude_if=lambda number: number is None)
    clip: str
    from_: Seconds = Field(alias="from")
    to: Seconds
    empty_share: float
    formats: dict[str, FormatKeys]
    note: str = NOTE
    warning: str | None = Field(default=None, exclude_if=lambda text: text is None)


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


def part_of(
    cut: Revision, shot: Shot, planned: PlannedSize, unfollowed: str = UNFOLLOWED
) -> Box:
    size = planned.width, planned.height
    crop = shot.clip.crops.get(planned.format)
    shape = planned.width / planned.height
    path = followed(shot.clip, shot.file, shape, crop, planned.mode, cut)
    return visible_part(shot, planned.format, size, planned.mode, path, unfollowed)


def _clip_range(shot: Shot, span: Span, rate: float, fps: float) -> Span:
    if shot.clip.freeze:
        held = held_picture(shot.video, shot.first_picture, rate, fps)
        return span_of_picture(held, rate)
    low, high = sorted(shot.due(edge - shot.starts) for edge in span)
    first = frame_at_or_before(low, rate)
    stop = max(first_frame_from(high, rate), first + 1)
    return rounded(first / rate), rounded(stop / rate)


def _span(shot: Shot, from_: Seconds | None, to: Seconds | None, fps: float) -> Span:
    start = shot.starts if from_ is None else from_
    end = shot.ends if to is None else to
    half_frame = 0.5 / fps
    inside = shot.starts - half_frame <= start < end <= shot.ends + half_frame
    if not inside:
        raise UserError(
            f"{start:g} to {end:g} s is not inside {shot.label.lower()}, which runs "
            f"from {shot.starts:g} to {shot.ends:g} s of the reel. Fix: change --from "
            "or --to"
        )
    return max(start, shot.starts), min(end, shot.ends)


def _anchor_in_clip(cut: SavedCutouts, number: float, anchor: Anchor) -> Point:
    found = cut.neighbours(number)
    if found and 0 <= found[2] <= 1:
        *frames, share = found
        before, after = (
            np.array(_anchor_in_clip(cut, each, anchor)) for each in frames
        )
        x, y = (before + (after - before) * share).tolist()
        return x, y
    matte = cut.matte(number)
    if not matte.any():
        return np.nan, np.nan
    left, top, wide, tall = exact_box(matte > 0)
    across, down = ANCHORS[anchor]
    return left + wide * across, top + tall * down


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


def smoothed(positions: Positions, reach: int) -> Positions:
    last = len(positions) - 1
    reaches = (min(reach, at, last - at) for at in range(len(positions)))
    means = [
        positions[at - r : at + r + 1].mean(axis=0) for at, r in enumerate(reaches)
    ]
    return np.asarray(means, np.float64)


def thinned(positions: Positions, tolerance: float) -> list[int]:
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


def time_in_span(frame: int, fps: float, span: Span) -> Seconds:
    start, end = (rounded(edge) for edge in span)
    return min(max(rounded(frame / fps), start), end)


def outside_spans(
    points: Positions, frames: range, fps: float, span: Span
) -> list[Span]:
    off = ((points < 0) | (points > 1)).any(axis=1)
    return [
        (
            time_in_span(frames.start + first, fps, span),
            time_in_span(frames.start + last + 1, fps, span),
        )
        for first, last in runs(off)
    ]


def _keys_of_format(
    shot: Shot,
    cuts: SavedCutouts,
    part: Box,
    frame: tuple[int, int],
    surround: Surround,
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
                shown_place_in(shot, cuts, number - first_of_shot, fps),
                tracking.anchor,
            )
            for number in frames
        ]
    )
    shown = in_frame(_filled(anchors), shot, part, frame, surround)
    smooth = smoothed(shown, int(tracking.smooth * fps / 2))
    shifted = (smooth + tracking.offset).round(POSITION_DIGITS)
    placed = np.clip(shifted, POSITION.low, POSITION.high)
    kept = thinned(placed, tracking.tolerance)
    x, y = (
        [
            Value(
                at=time_in_span(frames.start + at, fps, span),
                value=float(placed[at, axis]),
            )
            for at in kept
        ]
        for axis in (0, 1)
    )
    return FormatKeys(x=x, y=y, outside=outside_spans(shifted, frames, fps, span))


def _window_inset(folder: Folder, cut: Revision, number: int) -> Shot:
    inset = inset_numbered(cut.insets, number)
    if not inset.window:
        raise UserError(
            f"Inset {number} is not a window, so it is framed for its box and keys in "
            'parts of the frame would not fit it. Fix: set "window": true on the '
            "inset (pmag build)"
        )
    return shot_of(folder, number, clip_of_inset(inset), inset.from_, "Inset")


def _numbered_shot(folder: Folder, cut: Revision, number: int) -> Shot:
    clip_numbered(cut.clips, number)
    return shot_numbered(folder, cut, number)


def object_keys(
    folder: Folder,
    number: int,
    from_: Seconds | None,
    to: Seconds | None,
    tracking: Tracking,
    *,
    of_inset: bool = False,
) -> ObjectKeys:
    cut = load_revision(folder)
    find_shot = _window_inset if of_inset else _numbered_shot
    shot = find_shot(folder, cut, number)
    refuse_unfollowed(shot, UNFOLLOWED)
    found = presets(folder)
    span = _span(shot, from_, to, found.defaults.fps)
    framed = [
        (planned, part_of(cut, shot, planned))
        for planned in planned_sizes(folder, final=True)
    ]
    assert shot.file.clip
    rate = proxy_rate(folder, shot.file.clip)
    cuts = {
        fps: load_saved(
            saved_cutouts(
                folder,
                shot.file.clip,
                *_clip_range(shot, span, rate, fps),
                tracking.target,
                afterwards="run this again",
            )
        )
        for fps in {found.formats[planned.format].fps for planned, _ in framed}
    }
    present = np.concatenate([each.present for each in cuts.values()])
    formats = {
        planned.format: _keys_of_format(
            shot,
            cuts[found.formats[planned.format].fps],
            part,
            (planned.width, planned.height),
            surround_for(
                shot.clip.crops.get(planned.format), planned.mode, cut.settings.framing
            ),
            span,
            found.formats[planned.format].fps,
            tracking,
        )
        for planned, part in framed
    }
    return ObjectKeys.model_validate(
        {
            "inset" if of_inset else "shot": shot.number,
            "clip": shot.file.clip,
            "from": rounded(span[0]),
            "to": rounded(span[1]),
            "empty_share": round(1 - float(present.mean()), 3),
            "formats": formats,
            "warning": JUMPS
            if any(repeats_pictures(shot.clip, shot.file, fps) for fps in cuts)
            else None,
        }
    )
