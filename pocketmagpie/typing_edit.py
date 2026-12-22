import shlex
from bisect import bisect_right
from collections.abc import Callable
from typing import Any, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie import moves, timing
from pocketmagpie.assemble import Revision, begin
from pocketmagpie.edit import clip_numbered, revise
from pocketmagpie.framing import Box, view
from pocketmagpie.insets import SCALE, Inset, InsetBox, KeyedNumber
from pocketmagpie.keys import Key, value_at
from pocketmagpie.object_keys import part_of
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips
from pocketmagpie.render import followed, planned_sizes
from pocketmagpie.scan import File, moving_video
from pocketmagpie.shot_object import held, refuse_unfollowed, shot_numbered
from pocketmagpie.sound import Decibels, Placed
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at
from pocketmagpie.typing_camera import (
    Rest,
    Track,
    Typed,
    camera,
    grown,
    keyed_columns,
    taps,
    zoomed,
)
from pocketmagpie.typing_seen import Burst, typed_in

LEAST_ZOOM = 1.1
MOST_ZOOM = 4
AROUND_SHOWN_SECONDS = 3
TIME_NOISE = 1e-6
SAME_PART = 1e-3
UNFOLLOWED = "the typing zoom doesn't follow"


class Zoom(NamedTuple):
    zoom: float
    ease: Seconds
    taps: list[str]
    enter: str | None
    volume: Decibels

    @property
    def names(self) -> set[str]:
        return {*self.taps, *([self.enter] if self.enter else [])}


class Footage(NamedTuple):
    clip: str
    first_frame: int
    first_picture: Seconds
    due: list[Seconds]

    def slot(self, clip_time: Seconds) -> int:
        return bisect_right(self.due, clip_time + TIME_NOISE)

    def shows(self, clip_time: Seconds) -> bool:
        after_start = clip_time >= self.first_picture - TIME_NOISE
        return after_start and self.slot(clip_time) < len(self.due)


class Target(NamedTuple):
    name: str
    footage: Footage
    part: Box
    zoomed_parts: Callable[[Track], dict[str, Any]]


class BurstShown(State):
    from_: Seconds = Field(alias="from")
    to: Seconds
    sent: Seconds | None


class TypingZoom(State):
    alternative: str
    revision: int
    bursts: list[BurstShown]
    taps: int


def _footage(
    clip: str,
    first_frame: int,
    frames: int,
    first_picture: Seconds,
    due: Callable[[Seconds], Seconds],
    fps: float,
) -> Footage:
    times = [due((slot + 0.5) / fps) for slot in range(frames)]
    return Footage(clip, first_frame, first_picture, times)


def _refuse_still_or_backwards(name: str, freeze: bool, reverse: bool) -> None:
    how = "is frozen" if freeze else "plays backwards"
    if freeze or reverse:
        raise UserError(
            f"{name} {how}, and typing can only be followed as it was typed. Fix: "
            "take freeze or reverse off (pmag build)"
        )


def _one_part(parts: list[Box]) -> Box:
    if any(not np.allclose(part, parts[0], atol=SAME_PART) for part in parts):
        raise UserError(
            "Formats crop differently, and one move serves every format. Fix: set the "
            "project to one format (pmag set formats=...), then run this again"
        )
    return parts[0]


def _as_keys(values: Track, first: int, fps: float, names: list[str]) -> dict[str, Any]:
    columns = keyed_columns(values, first, fps)
    return {
        name: [key.model_dump() for key in column]
        for name, column in zip(names, columns, strict=True)
    }


def _shot_target(
    folder: Folder, cut: Revision, number: int, wanted: Zoom, fps: float
) -> Target:
    clip = clip_numbered(cut.clips, number)
    shot = shot_numbered(folder, cut, number)
    name = f"Clip {number}"
    _refuse_still_or_backwards(name, clip.freeze, clip.reverse)
    others = [use for use in clip.moves if use.move != "frame"]
    refuse_unfollowed(
        shot._replace(clip=clip.model_copy(update={"moves": others})), UNFOLLOWED
    )
    part = _one_part(
        [
            part_of(cut, shot, planned, UNFOLLOWED)
            for planned in planned_sizes(folder, final=True)
        ]
    )
    assert shot.file.clip
    first = frame_at(shot.starts, fps)
    frames = frame_at(shot.ends, fps) - first
    footage = _footage(shot.file.clip, first, frames, shot.first_picture, shot.due, fps)

    def zoomed_clips(track: Track) -> dict[str, Any]:
        values = zoomed(track, wanted.zoom)
        settings = moves.check("frame", _as_keys(values, 0, fps, ["zoom", "x", "y"]))
        use = moves.Use(move="frame", settings=settings)
        changed = [*cut.clips]
        changed[number - 1] = clip.model_copy(update={"moves": [use], "pinned": True})
        return {"clips": changed}

    return Target(name, footage, part, zoomed_clips)


def _inset_part(
    folder: Folder, cut: Revision, inset: Inset, file: File, name: str
) -> Box:
    found = []
    for planned in planned_sizes(folder, final=True):
        wide = inset.box.width * planned.width
        shape = wide / (inset.box.height * planned.height)
        crop = inset.crops.get(planned.format)
        part = view(moving_video(file), shape, inset.subject, crop, "fill")
        path = followed(inset, file, shape, crop, "fill", cut)
        found.append(held(part, path, name, planned.format, UNFOLLOWED))
    return _one_part(found)


def _value_at(amount: KeyedNumber, at: Seconds) -> float:
    return value_at(amount, at) if isinstance(amount, list) else amount


def _rest(box: InsetBox) -> Rest:
    scale = box.scale
    smallest = (
        min(scale, key=lambda key: key.value)
        if isinstance(scale, list)
        else Key(at=0, value=scale)
    )
    at = smallest.at
    return Rest(_value_at(box.x, at), _value_at(box.y, at), smallest.value)


def _inset_target(
    folder: Folder, cut: Revision, number: int, wanted: Zoom, fps: float
) -> Target:
    if not 1 <= number <= len(cut.insets):
        raise UserError(
            f"There is no inset {number}: the cut has {len(cut.insets)}. Fix: give the "
            "number of one of its insets, as pmag build lists them"
        )
    inset = cut.insets[number - 1]
    name = f"Inset {number}"
    _refuse_still_or_backwards(name, inset.freeze, inset.reverse)
    if inset.moves or inset.steady or inset.window:
        raise UserError(
            f"{name} has moves, steady or window, which {UNFOLLOWED}. Fix: build the "
            "inset without them (pmag build)"
        )
    rest = _rest(inset.box)
    if rest.scale * wanted.zoom > SCALE.high:
        raise UserError(
            f"{name} at {rest.scale:g} times --zoom {wanted.zoom:g} is more than the "
            f"{SCALE.high:g} a box can be scaled. Fix: lower --zoom, or give the box a "
            "larger width and height"
        )
    file = next((each for each in clips(folder) if each.id == inset.file), None)
    if file is None or file.clip is None:
        raise UserError(f"The file of {name} is gone. Fix: pmag build")
    video = moving_video(file)
    first = frame_at(inset.from_, fps)
    frames = frame_at(inset.to, fps) - first
    first_picture = begin(inset.in_, video)

    def due(inset_time: Seconds) -> Seconds:
        return first_picture + timing.clip_time(inset.speed, inset_time)

    footage = _footage(file.clip, first, frames, first_picture, due, fps)
    size = inset.box.width, inset.box.height

    def grown_insets(track: Track) -> dict[str, Any]:
        values = grown(track, rest, size, wanted.zoom)
        keyed = _as_keys(values, first, fps, ["x", "y", "scale"])
        box = InsetBox.model_validate(inset.box.model_dump() | keyed)
        changed = [*cut.insets]
        changed[number - 1] = inset.model_copy(update={"box": box})
        return {"insets": changed}

    part = _inset_part(folder, cut, inset, file, name)
    return Target(name, footage, part, grown_insets)


def _framed(burst: Burst, footage: Footage, part: Box) -> Typed | None:
    left, top, wide, high = part

    def inside(value: float) -> float:
        return min(1.0, max(0.0, value))

    keys = [
        (
            footage.slot(key.at),
            inside((key.x - left) / wide),
            inside((key.y - top) / high),
        )
        for key in burst.keys
        if footage.shows(key.at)
    ]
    if not keys:
        return None
    sent = None if burst.sent is None else footage.slot(burst.sent)
    return Typed(keys, sent)


def _typed_in_target(folder: Folder, target: Target) -> list[Typed]:
    footage = target.footage
    start = max(0.0, footage.first_picture - AROUND_SHOWN_SECONDS)
    end = footage.due[-1] + AROUND_SHOWN_SECONDS
    found = typed_in(folder, footage.clip, start, end)
    shown = [
        typed
        for burst in found.typing
        if (typed := _framed(burst, footage, target.part))
    ]
    if not shown:
        raise UserError(
            f"No typing in the part of {target.name.lower()} that is shown. Fix: check "
            f"pmag typing {footage.clip}, or move by hand with a frame move (pmag moves)"
        )
    return shown


def _entered(
    typed: list[Typed], footage: Footage, wanted: Zoom, fps: float
) -> list[Placed]:
    if wanted.enter is None:
        return []
    return [
        Placed(
            sound=wanted.enter,
            at=round((footage.first_frame + burst.sent) / fps, 6),
            volume=wanted.volume,
            align="peak",
        )
        for burst in typed
        if burst.sent is not None and burst.sent < len(footage.due)
    ]


def _without(
    placed: list[Placed], names: set[str], footage: Footage, fps: float
) -> list[Placed]:
    first, last = footage.first_frame, footage.first_frame + len(footage.due)
    return [
        each
        for each in placed
        if each.sound not in names or not first <= frame_at(each.at, fps) < last
    ]


def _shown_bursts(typed: list[Typed], footage: Footage, fps: float) -> list[BurstShown]:
    def at(slot: int) -> Seconds:
        return round((footage.first_frame + slot) / fps, 6)

    return [
        BurstShown.model_validate(
            {
                "from": at(burst.first),
                "to": at(burst.keys[-1][0]),
                "sent": None
                if burst.sent is None or burst.sent >= len(footage.due)
                else at(burst.sent),
            }
        )
        for burst in typed
    ]


def _command(number: int, inset: bool, wanted: Zoom) -> str:
    words = ["edit", "typing", str(number), *(["--inset"] if inset else [])]
    words += ["--zoom", f"{wanted.zoom:g}", "--ease", f"{wanted.ease:g}"]
    if wanted.taps:
        words += ["--taps", ",".join(wanted.taps)]
    if wanted.enter:
        words += ["--enter", wanted.enter]
    if wanted.names:
        words += ["--volume", f"{wanted.volume:g}"]
    return shlex.join(words)


def _refuse_zoom(zoom: float) -> None:
    if not LEAST_ZOOM <= zoom <= MOST_ZOOM:
        raise UserError(
            f"--zoom {zoom:g} can't be used. Fix: give {LEAST_ZOOM:g} to {MOST_ZOOM:g}"
        )


def zoom_on_typing(
    folder: Folder, number: int, inset: bool, wanted: Zoom
) -> TypingZoom:
    _refuse_zoom(wanted.zoom)
    for name in sorted(wanted.names):
        sounds.check(name)
    fps = presets(folder).defaults.fps
    found: dict[str, Any] = {}

    def change(old: Revision) -> dict[str, Any]:
        target_of = _inset_target if inset else _shot_target
        target = target_of(folder, old, number, wanted, fps)
        typed = _typed_in_target(folder, target)
        footage = target.footage
        track = camera(typed, len(footage.due), fps, wanted.ease)
        changed = target.zoomed_parts(track)
        pressed = [
            footage.first_frame + key[0] for burst in typed for key in burst.keys
        ]
        tapped = taps(pressed, wanted.taps, wanted.volume, fps) if wanted.taps else []
        if wanted.names:
            kept = _without(old.sounds, wanted.names, footage, fps)
            changed["sounds"] = [*kept, *tapped, *_entered(typed, footage, wanted, fps)]
        found.update(bursts=_shown_bursts(typed, footage, fps), taps=len(tapped))
        return changed

    new = revise(folder, _command(number, inset, wanted), change)
    return TypingZoom(alternative=new.alternative, revision=new.revision, **found)
