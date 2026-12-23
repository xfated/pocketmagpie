from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import groupby
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pocketmagpie import mattes, transitions
from pocketmagpie.assemble import Clip, Revision, footage_span
from pocketmagpie.colour import Grade
from pocketmagpie.effects import Use
from pocketmagpie.presets import built_in_vibes
from pocketmagpie.project import Look, ProjectSettings
from pocketmagpie.state import (
    ROUNDED_TIME_SECONDS,
    CheckSettings,
    Seconds,
    State,
    and_joined,
    frame_at,
)
from pocketmagpie.windows import Joined, plan, shot_frames

if TYPE_CHECKING:
    from pocketmagpie.moments import UnusedMoment
    from pocketmagpie.sheets import CutShort, SongPart
    from pocketmagpie.sound.standing import SoundLevel
    from pocketmagpie.vet import Vetted

MOST_ENTRIES = 20
DETAIL_JSON_CHARACTERS = 160
UNEVEN_FRAMES = 2
ANGLED = ("push", "slide", "wipe")
WHITE_BALANCE = {"warmth", "tint"}
TONE_CONTROLS = ("saturation", "exposure", "contrast")

type What = Literal[
    "warning",
    "song_change",
    "even_pace",
    "no_look",
    "cut_short",
    "clip_returns",
    "repeated",
    "unused_moments",
    "transitions",
    "uneven_transition",
    "comment",
    "not_vetted",
    "vetted_bad",
    "sound_buried",
    "sound_loud",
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


class TransitionUse(NamedTuple):
    number: int
    at: Seconds
    frames: int
    angle: float | None


def _entry(
    what: What, detail: str, at: Seconds | None = None, shots: Sequence[int] = ()
) -> ToFix:
    detail = _cut_to_fit(" ".join(detail.split()))
    at = None if at is None else round(at, 3)
    return ToFix(what=what, at=at, shots=list(shots), detail=detail)


def _json_characters(text: str) -> int:
    return len(json.dumps(text)) - len('""')


def _cut_to_fit(detail: str) -> str:
    if _json_characters(detail) <= DETAIL_JSON_CHARACTERS:
        return detail
    kept = detail[:DETAIL_JSON_CHARACTERS]
    while _json_characters(f"{kept}…") > DETAIL_JSON_CHARACTERS:
        kept = kept[:-1]
    return f"{kept}…"


def to_fix(
    cut: Revision,
    fps: float,
    footage_lengths: dict[str, Seconds],
    checks: CheckSettings,
    *,
    beat: Seconds,
    warnings: Sequence[str],
    song_parts: Sequence[SongPart],
    cut_short: Sequence[CutShort],
    unused_moments: Sequence[UnusedMoment],
    open_comments: Sequence[dict[str, Any]],
    vetted: Sequence[Vetted] = (),
    warning_shots: Mapping[str, Sequence[int]] | None = None,
    clip_names: Mapping[str, str] | None = None,
    sound_levels: Sequence[SoundLevel] = (),
) -> list[ToFix]:
    counts, borders = shot_frames(cut.clips, fps)
    starts = [border / fps for border in borders[:-1]]
    joined, _ = plan(cut.clips, counts, fps, footage_lengths)
    used = _transitions_used(cut.clips, joined, borders, fps)
    shots_of = warning_shots or {}
    found = [
        *(_comment(cut, each) for each in open_comments),
        *(
            _entry("warning", warning, shots=shots_of.get(warning, ()))
            for warning in dict.fromkeys(warnings)
        ),
        *_not_vetted(vetted),
        *_vetted_bad(vetted),
        *_no_look(cut, borders[-1] / fps),
        *_missed_changes(song_parts, borders, joined, beat, fps),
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
            if each.people is not False
        ),
        *_clip_returns(cut.clips, starts, checks.clip_returns, clip_names or {}),
        *_repeated(cut.clips, starts, fps),
        *_unused(unused_moments),
        *_too_many_kinds(used, checks.transition_kinds),
        *_uneven(used),
        *_sounds_off(sound_levels),
    ]
    if len(found) <= MOST_ENTRIES:
        return found
    rest = len(found) - MOST_ENTRIES + 1
    return [
        *found[: MOST_ENTRIES - 1],
        _entry("more", f"{rest} more entries are not listed."),
    ]


def _comment(cut: Revision, comment: dict[str, Any]) -> ToFix:
    head = (comment["revision"], comment["alternative"])
    if head != (cut.revision, cut.alternative):
        made_on = f"{comment['revision']}{comment['alternative']}"
        return _entry(
            "comment",
            f"Comment {comment['id']} on revision {made_on}: {comment['text']}",
        )
    return _entry(
        "comment",
        f"Comment {comment['id']}: {comment['text']}",
        comment["start"],
        [clip["slot"] for clip in comment["clips"]],
    )


def _not_vetted(vetted: Sequence[Vetted]) -> Iterator[ToFix]:
    ids = [each.place.id for each in vetted if each.verdict is None]
    if not ids:
        return
    noun = "place" if len(ids) == 1 else "places"
    yield _entry(
        "not_vetted",
        _naming_what_fits(
            ids,
            lambda named: (
                f"{len(ids)} {noun} nobody has looked at: {named}. Run pmag vet."
            ),
        ),
    )


def _naming_what_fits(names: Sequence[str], detail: Callable[[str], str]) -> str:
    named = len(names)
    while True:
        more = f" and {len(names) - named} more" if named < len(names) else ""
        text = detail(f"{', '.join(names[:named])}{more}")
        if named == 1 or _json_characters(text) <= DETAIL_JSON_CHARACTERS:
            return text
        named -= 1


def _vetted_bad(vetted: Sequence[Vetted]) -> Iterator[ToFix]:
    for place, _, verdict in vetted:
        if verdict and not verdict.good:
            yield _entry(
                "vetted_bad",
                f"{place.id} was judged bad: {verdict.seen}",
                place.at,
                place.shots,
            )


def _sounds_off(levels: Sequence[SoundLevel]) -> Iterator[ToFix]:
    groups: dict[tuple[str, str], list[SoundLevel]] = {}
    for each in sorted(levels, key=lambda level: level.at):
        if each.problem:
            groups.setdefault((each.problem, each.sound), []).append(each)
    for (problem, sound), uses in groups.items():
        named = f"{sound}, {len(uses)} use{'s' if len(uses) > 1 else ''}"
        if problem == "buried":
            worst = min(each.stands_out for each in uses)
            yield _entry(
                "sound_buried",
                f"{named}: buried, stands_out {worst:g} dB at worst. Turn it up, or "
                "lower the song there.",
                uses[0].at,
            )
        else:
            loudest = max(each.louder for each in uses if each.louder is not None)
            yield _entry(
                "sound_loud",
                f"{named}: far louder than the rest, by {loudest:g} dB at most. Turn "
                "it down.",
                uses[0].at,
            )


def _over_a_frame(fps: float) -> Seconds:
    return 1 / fps + ROUNDED_TIME_SECONDS


def _missed_changes(
    parts: Sequence[SongPart],
    borders: list[int],
    joined: dict[int, Joined],
    beat: Seconds,
    fps: float,
) -> Iterator[ToFix]:
    a_frame = _over_a_frame(fps)
    last_beat_starts = borders[-1] / fps - beat - ROUNDED_TIME_SECONDS
    in_transition = [
        range(first, first + window.frames)
        for border, window in joined.items()
        for first in [borders[border + 1] - window.before]
    ]
    for part in parts:
        if not part.change or part.on_screen:
            continue
        if part.start <= a_frame or part.start >= last_beat_starts:
            continue
        frame = frame_at(part.start, fps)
        if any(frame in window for window in in_transition):
            continue
        if part.cut is None or abs(part.cut) > a_frame:
            yield _entry(
                "song_change",
                "The song changes here, with no cut within a frame and nothing else "
                "starting within a beat.",
                part.start,
                [bisect_right(borders[:-1], frame)],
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
            f"{shortest:g} to {longest:g} s a shot; they must be "
            f"{least_difference * longest:.2g} s apart.",
        )


def _no_look(cut: Revision, reel_length: Seconds) -> Iterator[ToFix]:
    if _graded_for_a_look(cut.settings.grade) or _chose_a_look(cut.settings):
        return
    coloured = [
        (min(use.from_, reel_length), min(use.to, reel_length))
        for use in cut.effects
        if _colours_the_whole_frame(use)
    ]
    if _covered(coloured) < reel_length / 2:
        yield _entry(
            "no_look",
            "Nobody chose a look: no grade, look, tone or colour_map of yours "
            "colours half the reel.",
        )


def _graded_for_a_look(grade: Grade) -> bool:
    return grade.model_dump(exclude=WHITE_BALANCE) != Grade().model_dump(
        exclude=WHITE_BALANCE
    )


def _chose_a_look(settings: ProjectSettings) -> bool:
    look = settings.look
    if look.preset is None or look.strength == 0:
        return False
    return look not in (Look(), _built_in_vibe_look(settings.vibe))


def _built_in_vibe_look(vibe: str | None) -> Look | None:
    found = built_in_vibes().get(vibe or "")
    return Look.model_validate(found["look"]) if found else None


def _colours_the_whole_frame(use: Use) -> bool:
    if use.settings.get("object") or use.settings.get("mask"):
        return False
    if use.effect == "colour_map":
        return any(_keyed_values(use, "strength", 0.5))
    return use.effect == "tone" and _tone_changes(use) and _box_fills_the_frame(use)


def _tone_changes(use: Use) -> bool:
    return any(any(_keyed_values(use, name, 0)) for name in TONE_CONTROLS)


def _box_fills_the_frame(use: Use) -> bool:
    return all(
        min(_keyed_values(use, size, 1))
        >= 1 + 2 * max(abs(at - 0.5) for at in _keyed_values(use, centre, 0.5))
        for centre, size in (("x", "width"), ("y", "height"))
    )


def _keyed_values(use: Use, name: str, default: float) -> list[float]:
    given = use.settings.get(name, default)
    return [key["value"] for key in given] if isinstance(given, list) else [given]


def _repeated(clips: list[Clip], starts: list[Seconds], fps: float) -> Iterator[ToFix]:
    most_ignored = _over_a_frame(fps)
    earlier: list[tuple[int, Clip]] = []
    for number, clip in enumerate(clips, 1):
        if clip.freeze or clip.reverse:
            continue
        start, end = footage_span(clip)
        shared = {}
        for other_number, other in earlier:
            other_start, other_end = footage_span(other)
            both = (max(start, other_start), min(end, other_end))
            if other.file == clip.file and both[1] - both[0] > most_ignored:
                shared[other_number] = both
        earlier.append((number, clip))
        if shared:
            shots = [*shared, number]
            yield _entry(
                "repeated",
                f"Shots {and_joined(shots)} show {_covered(shared.values()):.2g} s of the same "
                "footage.",
                starts[number - 1],
                shots,
            )


def _times_on_screen(clips: list[Clip]) -> dict[str, list[list[int]]]:
    times: dict[str, list[list[int]]] = {}
    for file, run in groupby(enumerate(clips, 1), key=lambda each: each[1].file):
        times.setdefault(file, []).append([number for number, _ in run])
    return times


def _clip_returns(
    clips: list[Clip],
    starts: list[Seconds],
    most: int,
    names: Mapping[str, str],
) -> Iterator[ToFix]:
    often = sorted(
        (
            (file, runs)
            for file, runs in _times_on_screen(clips).items()
            if len(runs) > most
        ),
        key=lambda each: len(each[1]),
        reverse=True,
    )
    if not often:
        return
    counted = "1 clip is" if len(often) == 1 else f"{len(often)} clips are"
    times = "time" if most == 1 else "times"
    detail = _naming_what_fits(
        [f"{names.get(file, file)} {len(runs)}" for file, runs in often],
        lambda named: f"{counted} shown more than {most} {times}: {named}.",
    )
    runs = often[0][1]
    shots = [number for run in runs for number in run]
    yield _entry("clip_returns", detail, starts[runs[most][0] - 1], shots)


def _covered(spans: Iterable[tuple[Seconds, Seconds]]) -> Seconds:
    total, reached = 0.0, float("-inf")
    for start, end in sorted(spans):
        total += max(0.0, end - max(start, reached))
        reached = max(reached, end)
    return total


def _unused(moments: Sequence[UnusedMoment]) -> Iterator[ToFix]:
    if moments:
        ids = ", ".join(moment.id for moment in moments)
        yield _entry(
            "unused_moments",
            f"Checked moments that no shot shows: {len(moments)}: {ids}.",
        )


def _transitions_used(
    clips: list[Clip], joined: dict[int, Joined], borders: list[int], fps: float
) -> dict[str, list[TransitionUse]]:
    used: dict[str, list[TransitionUse]] = {}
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
            TransitionUse(
                number=border + 1,
                at=borders[border + 1] / fps,
                frames=window.frames,
                angle=None if angle is None else angle % 360,
            )
        )
    return used


def _too_many_kinds(used: dict[str, list[TransitionUse]], most: int) -> Iterator[ToFix]:
    if len(used) > most:
        yield _entry(
            "transitions",
            f"{len(used)} kinds of transition, more than {most}: {', '.join(used)}.",
            shots=sorted(each.number for uses in used.values() for each in uses),
        )


def _uneven(used: dict[str, list[TransitionUse]]) -> Iterator[ToFix]:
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
