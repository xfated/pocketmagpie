from __future__ import annotations

from bisect import bisect_right
from collections.abc import Iterator, Sequence
from itertools import combinations
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pocketmagpie import mattes, transitions
from pocketmagpie.assemble import Clip, Revision, footage_span
from pocketmagpie.state import CheckSettings, Seconds, State, frame_at
from pocketmagpie.windows import Joined, plan, shot_frames

if TYPE_CHECKING:
    from pocketmagpie.moments import UnusedMoment
    from pocketmagpie.sheets import CutShort, SongPart

MOST_ENTRIES = 20
DETAIL_CHARACTERS = 160
SAME_FOOTAGE_SECONDS = 1e-3
ROUNDED_TIME_SECONDS = 1e-3
UNEVEN_FRAMES = 2
ANGLED = ("push", "slide", "wipe")

type What = Literal[
    "warning",
    "song_change",
    "even_pace",
    "cut_short",
    "repeated",
    "unused_moments",
    "transitions",
    "uneven_transition",
    "comment",
    "more",
]


class ToFix(State):
    what: What
    at: Seconds | None
    shots: list[int]
    detail: str

    def line(self) -> str:
        where = "" if self.at is None else f" at {self.at:g} s"
        if self.shots:
            where += f", shots {', '.join(map(str, self.shots))}"
        return f"{self.what}{where}: {self.detail}"


class Used(NamedTuple):
    number: int
    at: Seconds
    frames: int
    angle: Any


def _entry(
    what: What, detail: str, at: Seconds | None = None, shots: Sequence[int] = ()
) -> ToFix:
    detail = " ".join(detail.split())
    if len(detail) > DETAIL_CHARACTERS:
        detail = f"{detail[: DETAIL_CHARACTERS - 1]}…"
    at = None if at is None else round(at, 3)
    return ToFix(what=what, at=at, shots=list(shots), detail=detail)


def to_fix(
    cut: Revision,
    fps: float,
    footage_lengths: dict[str, Seconds],
    checks: CheckSettings,
    *,
    warnings: Sequence[str],
    song_parts: Sequence[SongPart],
    cut_short: Sequence[CutShort],
    unused_moments: Sequence[UnusedMoment],
    open_comments: Sequence[dict[str, Any]],
) -> list[ToFix]:
    counts, borders = shot_frames(cut.clips, fps)
    starts = [border / fps for border in borders[:-1]]
    joined, _ = plan(cut.clips, counts, fps, footage_lengths)
    used = _transitions_used(cut.clips, joined, borders, fps)
    found = [
        *(_entry("warning", warning) for warning in warnings),
        *_missed_changes(song_parts, borders, fps),
        *_even_pace(song_parts, checks.even_pace),
        *(
            _entry(
                "cut_short",
                f"Shot {each.shot} ends {each.missing:g} s of the reel before this is "
                f"done: {each.what}",
                borders[each.shot] / fps,
                [each.shot],
            )
            for each in cut_short
        ),
        *_repeated(cut.clips, starts),
        *_unused(unused_moments),
        *_too_many_kinds(used, checks.transition_kinds),
        *_uneven(used),
        *(
            _entry(
                "comment",
                f"Comment {each['id']}: {each['text']}",
                each["start"],
                [clip["slot"] for clip in each["clips"]],
            )
            for each in open_comments
        ),
    ]
    if len(found) <= MOST_ENTRIES:
        return found
    rest = len(found) - MOST_ENTRIES + 1
    return [
        *found[: MOST_ENTRIES - 1],
        _entry("more", f"{rest} more entries are not listed."),
    ]


def _missed_changes(
    parts: Sequence[SongPart], borders: list[int], fps: float
) -> Iterator[ToFix]:
    a_frame = 1 / fps + ROUNDED_TIME_SECONDS
    for part in parts:
        if not part.change or part.on_screen:
            continue
        if part.cut is None or abs(part.cut) > a_frame:
            playing = bisect_right(borders[:-1], frame_at(part.start, fps))
            yield _entry(
                "song_change",
                "The song changes here, with no cut within a frame and nothing else "
                "starting within a beat.",
                part.start,
                [playing],
            )


def _even_pace(parts: Sequence[SongPart], least_difference: float) -> Iterator[ToFix]:
    averages = [part.average for part in parts if part.average and part.shots >= 2]
    if len(averages) < 2:
        return
    shortest, longest = min(averages), max(averages)
    if longest - shortest < least_difference * longest:
        yield _entry(
            "even_pace",
            f"The {len(averages)} parts of the song with two shots or more average "
            f"{shortest:g} to {longest:g} s a shot.",
        )


def _repeated(clips: list[Clip], starts: list[Seconds]) -> Iterator[ToFix]:
    forward = [
        (number, clip)
        for number, clip in enumerate(clips, 1)
        if not (clip.freeze or clip.reverse)
    ]
    for (first, before), (second, after) in combinations(forward, 2):
        if before.file != after.file:
            continue
        (start, end), (other_start, other_end) = map(footage_span, (before, after))
        shared = min(end, other_end) - max(start, other_start)
        if shared > SAME_FOOTAGE_SECONDS:
            yield _entry(
                "repeated",
                f"Shots {first} and {second} both show {shared:.2g} s of the same "
                "footage.",
                starts[second - 1],
                [first, second],
            )


def _unused(moments: Sequence[UnusedMoment]) -> Iterator[ToFix]:
    if moments:
        ids = ", ".join(moment.id for moment in moments)
        yield _entry(
            "unused_moments",
            f"Checked moments that no shot shows: {len(moments)}: {ids}.",
        )


def _transitions_used(
    clips: list[Clip], joined: dict[int, Joined], borders: list[int], fps: float
) -> dict[str, list[Used]]:
    used: dict[str, list[Used]] = {}
    for border, window in joined.items():
        then = clips[border].then
        kind, settings = then.transition, then.settings
        check = transitions.check
        if kind == "reveal":
            matte = settings["matte"]
            kind, settings = matte["matte"], matte.get("settings", {})
            check = mattes.check
        angle = check(kind, settings)["angle"] if kind in ANGLED else None
        used.setdefault(kind, []).append(
            Used(
                number=border + 1,
                at=borders[border + 1] / fps,
                frames=window.frames,
                angle=angle % 360 if isinstance(angle, int | float) else angle,
            )
        )
    return used


def _too_many_kinds(used: dict[str, list[Used]], most: int) -> Iterator[ToFix]:
    if len(used) > most:
        yield _entry(
            "transitions",
            f"{len(used)} kinds of transition, more than {most}: {', '.join(used)}.",
            shots=sorted(each.number for uses in used.values() for each in uses),
        )


def _uneven(used: dict[str, list[Used]]) -> Iterator[ToFix]:
    for kind, uses in used.items():
        frames = [each.frames for each in uses]
        differs = []
        if max(frames) - min(frames) > UNEVEN_FRAMES:
            differs.append(f"lengths of {min(frames)} to {max(frames)} frames")
        if any(each.angle != uses[0].angle for each in uses):
            differs.append("different angles")
        if differs:
            yield _entry(
                "uneven_transition",
                f"The {kind} transitions have {' and '.join(differs)}.",
                shots=[each.number for each in uses],
            )
