from itertools import pairwise
from typing import NamedTuple

from pocketmagpie import mattes, timing, transitions
from pocketmagpie.assemble import Clip
from pocketmagpie.state import Seconds
from pocketmagpie.transitions import CUT, Then, cut_frame, needs_overlap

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


def _joined(then: Then, length: Seconds, fps: float) -> Joined:
    frames = window_frames(length, fps)
    if not needs_overlap(then.transition):
        return Joined(frames, cut_frame(frames))
    return Joined(
        frames, {"centre": frames // 2, "before": frames, "after": 0}[then.align]
    )


def _unseen_dip(clip: Clip) -> str | None:
    given = clip.then.settings
    if given.get("fade_out") != 0 or given.get("hold"):
        return None
    return (
        f"Shot {clip.slot}: fade_out 0 brings the colour in at the cut, and the last "
        "shot has none, so it would never show. Fix: add hold, or raise fade_out"
    )


def last_shot_problem(clip: Clip) -> str | None:
    if clip.then.transition in LAST_SHOT_TRANSITIONS:
        return _unseen_dip(clip)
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
        elif problem := _missing_footage(clip, after, joined, fps, lengths):
            problems.append(f"{label} needs {problem}")
        else:
            windows[border] = joined
            taken = joined.after
    return windows, problems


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
