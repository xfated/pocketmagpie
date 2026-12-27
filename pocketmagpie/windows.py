from collections.abc import Mapping, Sequence
from functools import partial
from itertools import accumulate, pairwise
from typing import NamedTuple

from pocketmagpie import effects, mattes, timing, transitions
from pocketmagpie.assemble import Clip, reel_starts
from pocketmagpie.collage import Collage
from pocketmagpie.compose import CarryingShot
from pocketmagpie.insets import Inset
from pocketmagpie.state import Seconds, frame_at
from pocketmagpie.transitions import CUT, Then, cut_frame, needs_overlap, shots_needed

SPARE_TOLERANCE_SECONDS = 1e-4
LAST_SHOT_TRANSITIONS = (CUT, "dip")
SHORTEST_WINDOW_FRAMES = 2


class Joined(NamedTuple):
    frames: int
    before: int

    @property
    def after(self) -> int:
        return self.frames - self.before


def window_frames(length: Seconds, fps: float) -> int:
    return max(SHORTEST_WINDOW_FRAMES, round(length * fps))


def shot_frames(clips: list[Clip], fps: float) -> tuple[list[int], list[int]]:
    ends = accumulate((clip.length for clip in clips), initial=0.0)
    borders = [frame_at(end, fps) for end in ends]
    return [after - before for before, after in pairwise(borders)], borders


def _joined(then: Then, length: Seconds, fps: float) -> Joined:
    frames = window_frames(length, fps)
    if not needs_overlap(then.transition):
        return Joined(frames, cut_frame(frames))
    return Joined(
        frames, {"centre": frames // 2, "before": frames, "after": 0}[then.align]
    )


def middle_frame(then: Then, border: int, fps: float) -> float:
    if then.transition == CUT or then.length is None:
        return border
    joined = _joined(then, then.length, fps)
    return border - joined.before + joined.frames / 2


def _shot_ranges(counts: Sequence[int]) -> list[range]:
    return [range(*edges) for edges in pairwise(accumulate(counts, initial=0))]


def spans_without_windows(
    counts: Sequence[int], windows: Mapping[int, Joined]
) -> list[range]:
    spans = []
    for number, shot in enumerate(_shot_ranges(counts)):
        before, after = windows.get(number - 1), windows.get(number)
        first = shot.start + (before.after if before else 0)
        spans.append(
            range(first, max(first, shot.stop - (after.before if after else 0)))
        )
    return spans


def _shot_under(inset: Inset, clips: list[Clip]) -> int:
    shared = [
        min(inset.to, starts + clip.length) - max(inset.from_, starts)
        for clip, starts in reel_starts(clips)
    ]
    return shared.index(max(shared))


def carrying_shot(
    inset: Inset,
    clips: list[Clip],
    counts: Sequence[int],
    windows: Mapping[int, Joined],
) -> CarryingShot:
    number = _shot_under(inset, clips)
    shot = _shot_ranges(counts)[number]
    before, after = windows.get(number - 1), windows.get(number)
    return CarryingShot(
        number,
        range(
            shot.start - (before.before if before else 0),
            shot.stop + (after.after if after else 0),
        ),
    )


def in_shot_problems(
    insets: Sequence[Inset],
    clips: list[Clip],
    counts: Sequence[int],
    windows: Mapping[int, Joined],
    fps: float,
) -> list[str]:
    problems = []
    for number, inset in enumerate(insets, 1):
        if not inset.in_shot:
            continue
        covered = range(frame_at(inset.from_, fps), frame_at(inset.to, fps))
        shot, seen = carrying_shot(inset, clips, counts, windows)
        if _shared_frames(covered, seen) < len(covered):
            problems.append(
                f"Inset {number}: in_shot makes it part of shot {shot + 1}, which is "
                f"seen from {seen.start / fps:.3f} to {seen.stop / fps:.3f} s with its "
                "transitions. Fix: keep the inset inside that time, or leave out in_shot"
            )
    return problems


def _shared_frames(one: range, other: range) -> int:
    return min(one.stop, other.stop) - max(one.start, other.start)


def object_problems(
    uses: Sequence[effects.Use],
    counts: Sequence[int],
    windows: Mapping[int, Joined],
    fps: float,
) -> list[str]:
    spans = spans_without_windows(counts, windows)
    problems = []
    for number, use in enumerate(uses, 1):
        if not use.settings.get("object"):
            continue
        covered = effects.frames_between(use.from_, use.to, fps)
        if span := _span_to_move_into(covered, spans, fps):
            problems.append(
                f"effect {number}: {use.effect}: object needs the effect to stay inside "
                f"one shot, outside its transitions. Fix: keep it {span}, or leave "
                "object out"
            )
    return problems


def behind_problems(
    collages: Sequence[Collage],
    counts: Sequence[int],
    windows: Mapping[int, Joined],
    fps: float,
) -> list[str]:
    spans = spans_without_windows(counts, windows)
    problems = []
    for number, shown in enumerate(collages, 1):
        if not shown.behind:
            continue
        covered = effects.frames_between(shown.from_, shown.to, fps)
        if span := _span_to_move_into(covered, spans, fps):
            problems.append(
                f"collage {number}: behind needs the collage to stay inside one shot, "
                f"outside its transitions. Fix: keep it {span}, or leave behind out"
            )
    return problems


def _span_to_move_into(
    covered: range, spans: Sequence[range], fps: float
) -> str | None:
    nearest = max(spans, key=partial(_shared_frames, covered))
    if _shared_frames(covered, nearest) >= len(covered):
        return None
    return (
        f"from {nearest.start / fps:.3f} to {nearest.stop / fps:.3f} s (shot "
        f"{spans.index(nearest) + 1})"
    )


def last_shot_problem(clip: Clip) -> str | None:
    if clip.then.transition in LAST_SHOT_TRANSITIONS:
        return None
    return (
        f"Shot {clip.slot}: the last shot can only end with cut or dip, not "
        f"{clip.then.transition}"
    )


def plan(
    clips: list[Clip], counts: list[int], fps: float, lengths: dict[str, Seconds]
) -> tuple[dict[int, Joined], list[str]]:
    windows: dict[int, Joined] = {}
    problems: list[str] = []
    taken = 0
    for border, (clip, after) in enumerate(pairwise(clips)):
        used, taken = taken, 0
        then = clip.then
        if then.transition == CUT or then.length is None:
            continue
        joined = _joined(then, then.length, fps)
        label = f"Shot {clip.slot}: {then.transition} of {then.length:g} s"
        if counts[border] - used < joined.before or counts[border + 1] < joined.after:
            problems.append(
                f"{label} doesn't fit between the cuts of shots {clip.slot} and "
                f"{after.slot}. Fix: use a shorter length or another align"
            )
        elif (problem := _missing_footage(clip, after, joined, fps, lengths)) or (
            problem := _missing_shots(
                then.transition, counts[: border + 1], {**windows, border: joined}
            )
        ):
            problems.append(f"{label} needs {problem}")
        else:
            windows[border] = joined
            taken = joined.after
    return windows, problems


def _missing_shots(
    transition: str, counts: Sequence[int], windows: Mapping[int, Joined]
) -> str | None:
    needed = shots_needed(transition)
    seen_alone = [len(span) > 0 for span in spans_without_windows(counts, windows)]
    if needed == 1 or (seen_alone[-1] and sum(seen_alone) >= needed):
        return None
    return (
        f"its own shot and {needed - 1} earlier ones to be seen for a moment outside "
        "their transitions. Fix: use it later in the reel, or a shorter length"
    )


def _footage_missing(
    clip: Clip, frames: int, fps: float, length: Seconds, *, after_its_end: bool
) -> Seconds:
    if clip.freeze:
        return 0.0
    speed = timing.speed_at(clip.speed, clip.length if after_its_end else 0)
    spare = frames * speed / fps
    spare_is_past_out = after_its_end != clip.reverse
    if spare_is_past_out:
        return clip.out + spare - length
    return spare - clip.in_


def _missing_footage(
    clip: Clip, after: Clip, joined: Joined, fps: float, lengths: dict[str, Seconds]
) -> str | None:
    if not needs_overlap(clip.then.transition):
        return None
    missing_after = _footage_missing(
        clip, joined.after, fps, lengths[clip.file], after_its_end=True
    )
    missing_before = _footage_missing(
        after, joined.before, fps, lengths[after.file], after_its_end=False
    )
    if missing_after > SPARE_TOLERANCE_SECONDS:
        return (
            f"{missing_after:.2f} s more of {clip.file} after shot {clip.slot}. Fix: use "
            "a shorter length, another align, or trim the shot"
        )
    if missing_before > SPARE_TOLERANCE_SECONDS:
        return (
            f"{missing_before:.2f} s more of {after.file} before shot {after.slot}. "
            "Fix: use a shorter length, another align, or trim the shot"
        )
    return None


def used_versions(clips: list[Clip]) -> dict[str, str]:
    found: dict[str, str] = {}
    for clip in clips:
        name = clip.then.transition
        if name == CUT:
            continue
        found[f"transitions/{name}"] = str(transitions.find(name).version)
        if matte := clip.then.settings.get("matte"):
            found |= mattes.used_versions([matte["matte"]])
    return found
