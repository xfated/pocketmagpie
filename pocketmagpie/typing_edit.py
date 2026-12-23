import shlex
from bisect import bisect_right
from collections.abc import Callable
from typing import Any, NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie import moves, timing
from pocketmagpie.assemble import Revision, begin
from pocketmagpie.edit import clip_numbered, inset_numbered, reel_spans, revise
from pocketmagpie.framing import Box, view
from pocketmagpie.insets import SCALE, Inset, InsetBox, Rest
from pocketmagpie.object_keys import part_of
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips
from pocketmagpie.render import followed, planned_sizes
from pocketmagpie.scan import File, moving_video
from pocketmagpie.shot_object import held, refuse_unfollowed, shot_numbered
from pocketmagpie.sound import (
    LOUDEST_DECIBELS,
    QUIETEST_DECIBELS,
    Decibels,
    Placed,
)
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at
from pocketmagpie.typing_camera import (
    Track,
    TypedBurst,
    camera,
    grown,
    keyed_columns,
    taps,
    zoomed,
)
from pocketmagpie.typing_seen import Burst, KeyPress, typed_in

LEAST_ZOOM = 1.1
MOST_ZOOM = 4
AROUND_SHOWN_SECONDS = 3
TIME_NOISE = 1e-6
SAME_PART = 1e-3
# The caret is at a glyph's right edge, so one at the edge of the shown part is seen.
SHOWN_MARGIN_PART = 0.03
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
    elsewhere: list[range]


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


def _other_zoomed_uses(
    cut: Revision, file: str, fps: float, *, shot: int = 0, inset: int = 0
) -> list[range]:
    shots = [
        range(frame_at(began, fps), frame_at(until, fps))
        for number, (clip, (began, until)) in enumerate(
            zip(cut.clips, reel_spans(cut, fps), strict=True), 1
        )
        if clip.file == file
        and number != shot
        and any(use.move == "frame" for use in clip.moves)
    ]
    insets = [
        range(frame_at(each.from_, fps), frame_at(each.to, fps))
        for number, each in enumerate(cut.insets, 1)
        if each.file == file and number != inset and each.box.rest
    ]
    return [*shots, *insets]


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

    elsewhere = _other_zoomed_uses(cut, clip.file, fps, shot=number)
    return Target(name, footage, part, zoomed_clips, elsewhere)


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


def _rest(box: InsetBox, name: str) -> Rest:
    x, y, scale = box.x, box.y, box.scale
    if not (isinstance(x, list) or isinstance(y, list) or isinstance(scale, list)):
        return Rest(x=x, y=y, scale=scale)
    if box.rest is None:
        raise UserError(
            f"{name} has keys of x, y or scale, so where it rests isn't known. Fix: "
            "give the entrance an inset of its own, and follow the typing in another "
            "with plain x, y and scale (pmag build)"
        )
    return box.rest


def _inset_target(
    folder: Folder, cut: Revision, number: int, wanted: Zoom, fps: float
) -> Target:
    inset = inset_numbered(cut.insets, number)
    name = f"Inset {number}"
    _refuse_still_or_backwards(name, inset.freeze, inset.reverse)
    if inset.moves or inset.steady or inset.window:
        raise UserError(
            f"{name} has moves, steady or window, which {UNFOLLOWED}. Fix: build the "
            "inset without them (pmag build)"
        )
    if inset.matte_over == "frame":
        raise UserError(
            f"{name} has matte_over frame, which {UNFOLLOWED}: the box can't be scaled "
            "under its matte. Fix: build the inset without it (pmag build)"
        )
    if inset.box.rotation:
        raise UserError(
            f"{name} has rotation, which {UNFOLLOWED}. Fix: build the inset without "
            "it (pmag build)"
        )
    rest = _rest(inset.box, name)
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
        kept = inset.box.model_dump() | keyed | {"rest": rest.model_dump()}
        box = InsetBox.model_validate(kept)
        changed = [*cut.insets]
        changed[number - 1] = inset.model_copy(update={"box": box})
        return {"insets": changed}

    part = _inset_part(folder, cut, inset, file, name)
    elsewhere = _other_zoomed_uses(cut, inset.file, fps, inset=number)
    return Target(name, footage, part, grown_insets, elsewhere)


def _is_shown(share: float) -> bool:
    return -SHOWN_MARGIN_PART <= share <= 1 + SHOWN_MARGIN_PART


def _framed(burst: Burst, footage: Footage, part: Box) -> TypedBurst | None:
    left, top, wide, high = part

    def inside(value: float) -> float:
        return min(1.0, max(0.0, value))

    places = [
        (footage.slot(key.at), (key.x - left) / wide, (key.y - top) / high)
        for key in burst.keys
        if footage.shows(key.at)
    ]
    keys = [
        KeyPress(slot, inside(x), inside(y))
        for slot, x, y in places
        if _is_shown(x) and _is_shown(y)
    ]
    if not keys:
        return None
    sent = None if burst.sent is None else footage.slot(burst.sent)
    return TypedBurst(keys, sent)


def _typed_in_target(folder: Folder, target: Target) -> list[TypedBurst]:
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
            f"pmag typing {footage.clip}, then give it a crop that shows the typing "
            "(pmag build), show it whole in an inset and use --inset, or move by hand "
            "(pmag moves)"
        )
    return shown


def _entered(
    typed: list[TypedBurst], footage: Footage, wanted: Zoom, fps: float
) -> list[Placed]:
    if not wanted.enter:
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


def _clips_used(folder: Folder, cut: Revision) -> set[str]:
    used = {clip.file for clip in cut.clips} | {inset.file for inset in cut.insets}
    return {file.clip for file in clips(folder) if file.clip and file.id in used}


def without_earlier(
    placed: list[Placed],
    clip: str,
    now: range,
    elsewhere: list[range],
    in_the_cut: set[str],
    fps: float,
) -> list[Placed]:
    def stays(use: Placed) -> bool:
        if use.typing_of != clip:
            return use.typing_of is None or use.typing_of in in_the_cut
        frame = frame_at(use.at, fps)
        return frame not in now and any(frame in span for span in elsewhere)

    return [use for use in placed if stays(use)]


def _shown_bursts(
    typed: list[TypedBurst], footage: Footage, fps: float
) -> list[BurstShown]:
    def at(slot: int) -> Seconds:
        return round((footage.first_frame + slot) / fps, 6)

    return [
        BurstShown.model_validate(
            {
                "from": at(burst.first),
                "to": at(burst.keys[-1].frame),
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


def _refuse_volume(volume: Decibels) -> None:
    if not QUIETEST_DECIBELS <= volume <= LOUDEST_DECIBELS:
        raise UserError(
            f"--volume {volume:g} can't be used. Fix: give {QUIETEST_DECIBELS:g} to "
            f"{LOUDEST_DECIBELS:g}"
        )


def zoom_on_typing(
    folder: Folder, number: int, inset: bool, wanted: Zoom
) -> TypingZoom:
    _refuse_zoom(wanted.zoom)
    _refuse_volume(wanted.volume)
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
            footage.first_frame + key.frame for burst in typed for key in burst.keys
        ]
        tapped = taps(pressed, wanted.taps, wanted.volume, fps) if wanted.taps else []
        if wanted.names:
            now = range(footage.first_frame, footage.first_frame + len(footage.due))
            in_the_cut = _clips_used(folder, old)
            kept = without_earlier(
                old.sounds, footage.clip, now, target.elsewhere, in_the_cut, fps
            )
            made = [*tapped, *_entered(typed, footage, wanted, fps)]
            marked = [
                use.model_copy(update={"typing_of": footage.clip}) for use in made
            ]
            changed["sounds"] = [*kept, *marked]
        found.update(bursts=_shown_bursts(typed, footage, fps), taps=len(tapped))
        return changed

    new = revise(folder, _command(number, inset, wanted), change)
    return TypingZoom(alternative=new.alternative, revision=new.revision, **found)
