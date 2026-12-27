import json
import math
import re
from collections.abc import Callable, Sequence
from itertools import pairwise
from typing import Any, NamedTuple

from pocketmagpie import edit, joins
from pocketmagpie.assemble import Clip, Revision, load_revision
from pocketmagpie.mattes.subject import MOST_PIECES
from pocketmagpie.piece_landings import lies_in_its_own_shot
from pocketmagpie.presets import presets
from pocketmagpie.proxies import kept_clips
from pocketmagpie.song import Beats, load_song
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at
from pocketmagpie.transitions.base import CUT

DULL = "dull"
DIM_BUT_VISIBLE_STOPS = -3
RESTS: dict[str, dict[str, float]] = {
    DULL: {"saturation": -0.6, "contrast": -0.4},
    "grey": {"saturation": -1},
    "dark": {"exposure": DIM_BUT_VISIBLE_STOPS},
}
NONE_ON, ALL_ON = "-", "all"
DULLING_EFFECTS = ("tone", "flat")


class Wanted(NamedTuple):
    pieces: str
    boxes: Sequence[str] = ()
    at: Sequence[str] = ()
    of: joins.ObjectKind = "things"
    cells: str | None = None
    seed: int = 0
    steps: str | None = None
    start: str | None = None
    every: str = joins.HITS
    rest: str = DULL
    flash: str | None = None
    flash_seconds: float | None = None
    replace: bool = False


class Step(State):
    at: Seconds
    on: list[int]


class Pop(State):
    alternative: str
    revision: int | None
    steps: list[Step]
    back: Seconds
    insets: list[int]
    effects: list[int]
    warnings: list[str]
    added: list[dict[str, Any]] | None = None


def steps_of(text: str | None, count: int) -> list[list[int]]:
    if text is None:
        return [[number] for number in range(1, count + 1)]
    steps = [_step(each.strip(), count) for each in text.split("/")]
    if not any(steps):
        raise UserError(
            f"--steps {text!r} turns no piece on. Fix: name a piece in at least one step"
        )
    return steps


def _step(text: str, count: int) -> list[int]:
    if text == NONE_ON:
        return []
    if text == ALL_ON:
        return list(range(1, count + 1))
    if not re.fullmatch(r"\d+(\s*\+\s*\d+)*", text):
        raise UserError(
            f"--steps: {text!r} can't be read. Fix: give steps such as "
            "'1 / - / 1+3 / all'"
        )
    numbers = sorted({int(each) for each in text.split("+")})
    if missing := [each for each in numbers if not 1 <= each <= count]:
        raise UserError(
            f"--steps names piece {missing[0]}, but there are {count}. Fix: give "
            f"numbers from 1 to {count}"
        )
    return numbers


def step_frames(
    wanted: Wanted,
    steps: int,
    shot: range,
    fps: float,
    hits: Callable[[], list[int]],
    beat_time: Callable[[float], Seconds],
) -> list[int]:
    count = steps + 1
    every = wanted.every
    if "," in every:
        frames = _listed(wanted, count, fps, beat_time)
    else:
        start = shot.start
        if wanted.start is not None:
            start = frame_at(joins.time_of(wanted.start, beat_time, "--start"), fps)
        if every == joins.HITS:
            frames = _on_hits(hits(), start, count)
        else:
            frames = _spaced(every, start, count, fps)
    if not all(before < after for before, after in pairwise(frames)):
        raise UserError(
            "--every times must go up, each on a frame of its own. Fix: change them"
        )
    if frames[0] < shot.start or frames[-1] >= shot.stop:
        raise UserError(
            f"The steps run from {frames[0] / fps:g} to {frames[-1] / fps:g} s, but "
            f"the shot from {shot.start / fps:g} to {shot.stop / fps:g} s. Fix: keep "
            "them inside the shot, with a later --start, a smaller --every or fewer "
            "--steps"
        )
    return frames


def _listed(
    wanted: Wanted, count: int, fps: float, beat_time: Callable[[float], Seconds]
) -> list[int]:
    if wanted.start is not None:
        raise UserError(
            "--start does nothing with a list of times. Fix: leave out --start"
        )
    times = [joins.time_of(each.strip(), beat_time) for each in wanted.every.split(",")]
    if len(times) != count:
        raise UserError(
            f"--every gives {len(times)} times for {count - 1} steps. Fix: give "
            f"{count}, one for each step and one when the whole shot comes back"
        )
    return [frame_at(each, fps) for each in times]


def _on_hits(hits: Sequence[int], start: int, count: int) -> list[int]:
    later = sorted({each for each in hits if each >= start})
    if len(later) < count:
        raise UserError(
            f"There are only {len(later)} song hits from the start on, and {count} "
            "are needed. Fix: fewer --steps, or --every with seconds"
        )
    return later[:count]


def _spaced(every: str, start: int, count: int, fps: float) -> list[int]:
    if not re.fullmatch(r"\d*\.?\d+", every):
        raise UserError(
            f"--every {every!r} can't be read. Fix: give hits, seconds, or reel times "
            "and beats such as 3.5,12b"
        )
    step = float(every) * fps
    if step < 1 - 1e-6:
        raise UserError(
            f"--every {every} is under one frame. Fix: give at least {1 / fps:.3f}"
        )
    return [start + math.floor(number * step + 0.5) for number in range(count)]


def runs_of(
    piece: int, steps: Sequence[list[int]], frames: Sequence[int]
) -> list[tuple[int, int]]:
    found: list[tuple[int, int]] = []
    for step, (first, stop) in zip(steps, pairwise(frames), strict=True):
        if piece not in step:
            continue
        if found and found[-1][1] == first:
            found[-1] = (found[-1][0], stop)
        else:
            found.append((first, stop))
    return found


def _shown(
    pieces: Sequence[joins.Piece],
    steps: Sequence[list[int]],
    frames: Sequence[int],
    span: joins.Span,
) -> list[joins.Shown]:
    runs = sorted(
        (first, number, stop)
        for number in range(1, len(pieces) + 1)
        for first, stop in runs_of(number, steps, frames)
    )
    return [
        joins.Shown(
            pieces[number - 1],
            span.seconds(first),
            None if stop == span.end else span.seconds(stop),
        )
        for first, number, stop in runs
    ]


def _refuse_too_many(count: int, what: str) -> None:
    if count > MOST_PIECES:
        raise UserError(
            f"At most {MOST_PIECES} {what}, but there are {count}. Fix: fewer pieces "
            "or fewer steps"
        )


def _cells_that_go_at_once(text: str | None) -> dict[str, int] | None:
    cells = joins.cells_of(text)
    return cells and cells | {"hold": 0}


def _dulling(rest: str, span: joins.Span) -> dict[str, Any]:
    settings: dict[str, Any]
    if rest in RESTS:
        effect, settings = "tone", dict(RESTS[rest])
    else:
        effect, settings = "flat", {"colour": rest}
    return {
        "effect": effect,
        "from": span.seconds(span.first),
        "to": span.seconds(span.end),
        "settings": settings | {"under_insets": True},
    }


def _without_earlier_pop(
    cut: Revision,
    plan: dict[str, Any],
    clip: Clip,
    shot: range,
    fps: float,
    replace: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    total = frame_at(edit.reel_length(cut), fps)
    shown = [each for each in cut.insets if frame_at(each.from_, fps) < total]
    earlier = {
        number: (frame_at(inset.from_, fps), frame_at(inset.to, fps))
        for number, inset in enumerate(shown)
        if lies_in_its_own_shot(inset, clip.file, shot.start, shot.stop, fps)
    }
    if earlier and not replace:
        names = ", ".join(str(number + 1) for number in earlier)
        raise UserError(
            f"Insets {names} already pop this shot, and another set would be stacked "
            "on them. Fix: add --replace to take them out first"
        )
    spans = set(earlier.values())

    def is_earlier_dulling(effect: dict[str, Any]) -> bool:
        return (
            effect["effect"] in DULLING_EFFECTS
            and effect.get("settings", {}).get("under_insets", False)
            and (frame_at(effect["from"], fps), frame_at(effect["to"], fps)) in spans
        )

    insets = [
        each
        for number, each in enumerate(plan.get("insets", []))
        if number not in earlier
    ]
    effects = [each for each in plan.get("effects", []) if not is_earlier_dulling(each)]
    return insets, effects


def _warnings(
    cut: Revision, number: int, shot: range, frames: Sequence[int], fps: float
) -> list[str]:
    clip = cut.clips[number - 1]
    found = []
    if names := joins.unfollowed_by_insets(clip):
        found.append(
            f"Shot {number} has {', '.join(names)}, which an inset does not copy, so "
            "the pieces would not line up."
        )
    edges = []
    if number > 1:
        edges.append((cut.clips[number - 2].then, shot.start))
    if number < len(cut.clips):
        edges.append((clip.then, shot.stop))
    for then, border in edges:
        reach = frame_at(then.length or 0, fps)
        if then.transition != CUT and (frames[0] - reach < border < frames[-1] + reach):
            found.append(
                f"The steps run into the {then.transition} of this shot, where the "
                "pieces show this shot alone."
            )
    return found


def pop(folder: Folder, number: int, wanted: Wanted, dry_run: bool) -> Pop:
    cut = load_revision(folder)
    if not 1 <= number <= len(cut.clips):
        raise UserError(
            f"There is no shot {number}. Fix: give a number from 1 to {len(cut.clips)}"
        )
    clip = cut.clips[number - 1]
    if not clip.freeze and not isinstance(clip.speed, int | float):
        raise UserError(
            f"Shot {number} has a keyed speed, which the pieces can't follow. Fix: "
            "give it one speed, or pop another shot"
        )
    fps = presets(folder).defaults.fps
    starts, ends = edit.reel_spans(cut, fps)[number - 1]
    shot = range(frame_at(starts, fps), frame_at(ends, fps))
    found = joins.layout(
        joins.Wanted(
            wanted.pieces,
            wanted.boxes,
            wanted.at,
            wanted.of,
            wanted.cells,
            seed=wanted.seed,
        ),
        joins.frame_aspect(folder),
    )
    _refuse_too_many(len(found.pieces), "pieces")
    steps = steps_of(wanted.steps, len(found.pieces))
    frames = step_frames(
        wanted,
        len(steps),
        shot,
        fps,
        lambda: joins.hit_frames(folder, cut, fps),
        lambda beat: Beats.of(load_song(folder), cut.settings.song, fps).time(beat),
    )
    span = joins.Span(frames[0], frames[-1], frames[-1], fps)
    shown = _shown(found.pieces, steps, frames, span)
    if wanted.pieces == "objects":
        _refuse_too_many(len(shown), "times that objects go on")
    matte = joins.matte_of(shown, wanted.of, _cells_that_go_at_once(wanted.cells))
    plan = edit.show(folder, as_seconds=True)
    inset = joins.as_the_shot(
        plan["clips"][number - 1], clip, shot.start, shot.stop, span, matte
    )
    warnings = _warnings(cut, number, shot, frames, fps)
    file = next(each for each in kept_clips(folder) if each.id == clip.file)
    framed = joins.framed_as_the_shot(folder, clip, file, "The shot", "the pieces")
    if framed.crops:
        inset["crops"] = framed.crops
    warnings += framed.warnings
    if flash := joins.flash_of(wanted.flash, wanted.flash_seconds):
        inset["flash"] = flash.model_dump(mode="json")
    dulling = _dulling(wanted.rest, span)
    insets, effects = _without_earlier_pop(cut, plan, clip, shot, fps, wanted.replace)
    plan["insets"] = [*insets, inset]
    plan["effects"] = [*effects, dulling]
    command = joins.command_of("pop", number, wanted)
    built = edit.build(folder, json.dumps(plan), dry_run, command)
    return Pop(
        alternative=built.alternative,
        revision=built.revision,
        steps=[
            Step(at=span.seconds(at), on=on)
            for at, on in zip(frames[:-1], steps, strict=True)
        ],
        back=span.seconds(frames[-1]),
        insets=[len(plan["insets"])],
        effects=[len(plan["effects"])],
        warnings=[*warnings, *built.warnings],
        added=[inset, dulling] if dry_run else None,
    )
