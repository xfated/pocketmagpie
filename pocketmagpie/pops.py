import json
import re
from collections.abc import Callable, Sequence
from itertools import pairwise
from typing import Any, NamedTuple

from pydantic import Field

from pocketmagpie import edit, grid_lines, joins
from pocketmagpie.assemble import Revision, assemble_step, load_revision
from pocketmagpie.effects.base import Use
from pocketmagpie.insets import Inset
from pocketmagpie.mattes.boxes import MOST_BOXES
from pocketmagpie.mattes.subject import MOST_PIECES
from pocketmagpie.presets import presets
from pocketmagpie.proxies import kept_clips
from pocketmagpie.song import Beats, load_song, reel_seconds
from pocketmagpie.state import Folder, Seconds, State, UserError, frame_at, locked
from pocketmagpie.transitions.base import CUT

DULL = "dull"
DIM_BUT_VISIBLE_STOPS = -3
DULLING_EFFECTS = ("tone", "flat")
RESTS: dict[str, dict[str, float]] = {
    DULL: {"saturation": -0.6, "contrast": -0.4},
    "grey": {"saturation": -1},
    "dark": {"exposure": DIM_BUT_VISIBLE_STOPS},
}
NONE_ON, ALL_ON = "-", "all"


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
    lines: bool | None = None
    line_colour: str = "white"
    lines_around: float = grid_lines.AROUND_SECONDS
    loose: float = joins.LOOSE_CELL_PART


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
    replaced: list[joins.Replaced]
    warnings: list[str]
    added: list[dict[str, Any]] | None = None
    lines: list[dict[str, Any]] = Field(default_factory=list)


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
            start = frame_at(reel_seconds(wanted.start, "--start", beat_time), fps)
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
    times = [
        reel_seconds(each.strip(), "--every", beat_time)
        for each in wanted.every.split(",")
    ]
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
    if not re.fullmatch(joins.SECONDS_APART, every):
        raise UserError(
            f"--every {every!r} can't be read. Fix: give hits, seconds, or reel times "
            "and beats such as 3.5,12b"
        )
    return [start + each for each in joins.frames_apart(every, count, fps)]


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


def _refuse_too_many(count: int, most: int, what: str) -> None:
    if count > most:
        raise UserError(
            f"At most {most} {what}, but there are {count}. Fix: fewer pieces or "
            "fewer steps"
        )


def _cells_that_go_at_once(cells: dict[str, int] | None) -> dict[str, int] | None:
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


def _dulls(use: Use, inset: Inset, fps: float) -> bool:
    return (
        use.effect in DULLING_EFFECTS
        and use.settings.get("under_insets", False)
        and _frames(use.from_, use.to, fps) == _frames(inset.from_, inset.to, fps)
    )


def _frames(start: Seconds, end: Seconds, fps: float) -> range:
    return range(frame_at(start, fps), frame_at(end, fps))


def _inside(inset: Inset, shot: range, fps: float) -> bool:
    frames = _frames(inset.from_, inset.to, fps)
    return shot.start <= frames.start and frames.stop <= shot.stop


def _earlier_pop(cut: Revision, shot: range, fps: float) -> tuple[set[int], set[int]]:
    popped = {
        number: inset
        for number, inset in enumerate(joins.shown_before_the_end(cut, fps))
        if inset.made_by == "pop" and _inside(inset, shot, fps)
    }
    shown = joins.shown_effects(cut, fps)
    dulled = {
        number
        for number, use in enumerate(shown)
        if any(_dulls(use, inset, fps) for inset in popped.values())
    }
    lined = {
        number
        for number, stretch in grid_lines.made_lines(shown, "pop", fps).items()
        if popped and shot.start <= stretch.frames.start < shot.stop
    }
    return set(popped), dulled | lined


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
    with locked(assemble_step(folder).lock):
        return _pop(folder, number, wanted, dry_run)


def _pop(folder: Folder, number: int, wanted: Wanted, dry_run: bool) -> Pop:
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
            loose=wanted.loose,
        ),
        joins.frame_aspect(folder),
    )
    if wanted.pieces == "objects":
        _refuse_too_many(len(found.pieces), MOST_PIECES, "objects")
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
        _refuse_too_many(len(shown), MOST_PIECES, "times that objects go on")
    else:
        _refuse_too_many(len(shown), MOST_BOXES, "times that boxes go on")
    matte = joins.matte_of(
        shown, wanted.of, _cells_that_go_at_once(found.cells), found.dilate
    )
    lines = grid_lines.lines_of(
        found.lined_grid, wanted.lines, wanted.line_colour, wanted.lines_around
    )
    plan = edit.show(folder, as_seconds=True)
    inset = joins.as_the_shot(
        plan["clips"][number - 1], clip, shot.start, shot.stop, span, matte
    )
    warnings = _warnings(cut, number, shot, frames, fps)
    file = next(each for each in kept_clips(folder) if each.id == clip.file)
    warnings += joins.framed_as_the_shot(
        folder, inset, clip, file, "The shot", "the pieces"
    )
    if flash := joins.flash_of(wanted.flash, wanted.flash_seconds):
        inset["flash"] = flash.model_dump(mode="json")
    dulling = _dulling(wanted.rest, span)
    earlier_insets, earlier_effects = _earlier_pop(cut, shot, fps)
    inset = joins.made_by("pop", inset)
    swap = joins.swapped(
        plan.get("insets", []),
        earlier_insets,
        [inset],
        wanted.replace,
        "pop this shot",
    )
    plan["insets"] = swap.insets
    stretch = lines.over(span.first, span.end, span.end, shot, fps)
    relined = grid_lines.drawn_once(
        joins.shown_effects(cut, fps),
        "pop",
        [stretch] if stretch else [],
        earlier_effects,
        fps,
    )
    effects = relined.of_the_laid(plan.get("effects", []), fps)
    added_lines = [grid_lines.effect_of(each, "pop", fps) for each in relined.added]
    plan["effects"] = [*effects, dulling, *added_lines]
    warnings += [*swap.warnings, *lines.warnings]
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
        insets=swap.added,
        replaced=swap.replaced,
        effects=list(range(len(effects) + 1, len(plan["effects"]) + 1)),
        warnings=[*warnings, *built.warnings],
        added=[inset, dulling] if dry_run else None,
        lines=added_lines,
    )
