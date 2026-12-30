from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from itertools import groupby, pairwise
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pocketmagpie import mattes, transitions
from pocketmagpie.assemble import Clip, Revision, footage_runs_on, footage_span
from pocketmagpie.beat_cuts import ON_BEAT_SECONDS, falls_between_beats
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
    from pocketmagpie.ink import Ink
    from pocketmagpie.moments import UnusedMoment
    from pocketmagpie.piece_landings import Arrival, Landing, Landings
    from pocketmagpie.reference_check import (
        Inks,
        Places,
        ReferenceCheck,
        RunCompared,
        WordOff,
    )
    from pocketmagpie.sheets import CutShort, SongPart
    from pocketmagpie.sound.standing import SoundLevel, VoiceLevel
    from pocketmagpie.vet import Vetted

MOST_ENTRIES = 20
DETAIL_JSON_CHARACTERS = 160
UNEVEN_FRAMES = 2
ANGLED = ("push", "slide", "wipe")
WHITE_BALANCE = {"warmth", "tint"}
DRAWN_OVER_A_CUT = ("path", "trace", "shape", "map", "flare", "light_leak")
TONE_CONTROLS = ("saturation", "exposure", "contrast")

type ShotNumber = int
type What = Literal[
    "warning",
    "song_change",
    "reference_cuts",
    "reference_words",
    "reference_left_out",
    "reference_place",
    "reference_ink",
    "plain_run",
    "off_beat_cuts",
    "hits_alone",
    "even_pace",
    "no_look",
    "darker",
    "piece_jumps",
    "piece_unseen",
    "piece_off_hit",
    "cut_short",
    "clip_returns",
    "repeated",
    "unused_moments",
    "transitions",
    "overused_transition",
    "uneven_transition",
    "comment",
    "not_vetted",
    "vetted_bad",
    "sound_buried",
    "sound_loud",
    "song_near_voice",
    "more",
]


class Brightness(NamedTuple):
    ungraded: float
    draft: float


class CheckEntry(State):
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
) -> CheckEntry:
    detail = _cut_to_fit(" ".join(detail.split()))
    at = None if at is None else round(at, 3)
    return CheckEntry(what=what, at=at, shots=list(shots), detail=detail)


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
    open_comments: Sequence[dict[str, Any]],
    vetted: Sequence[Vetted] = (),
    warning_shots: Mapping[str, Sequence[int]] | None = None,
    reference: ReferenceCheck | None = None,
    sound_levels: Sequence[SoundLevel] = (),
    voice_levels: Sequence[VoiceLevel] = (),
    brightness: Brightness | None = None,
    landings: Landings | None = None,
    scenes_may_return: bool = False,
) -> list[CheckEntry]:
    borders, joined = _joined_shots(cut, fps, footage_lengths)
    starts = [border / fps for border in borders[:-1]]
    shots_of = warning_shots or {}
    found = [
        *(_comment(cut, each) for each in open_comments),
        *(
            _entry("warning", warning, shots=shots_of.get(warning, ()))
            for warning in dict.fromkeys(warnings)
        ),
        *_not_vetted(vetted),
        *_vetted_bad(vetted),
        *_darker(brightness, checks.darker),
        *_piece_jumps(landings, checks.piece_jump),
        *_pieces_unseen(landings),
        *_missed_changes(song_parts, borders, joined, beat, fps),
        *reference_entries(reference, checks),
        *(
            []
            if scenes_may_return
            else _repeats_of_its_own(cut, starts, fps, reference, checks)
        ),
        *_sounds_off(sound_levels),
        *_song_near_voices(voice_levels, checks.song_near_voice),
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
    ]
    return _no_more_than_fit(found)


def optional_notes(
    cut: Revision,
    fps: float,
    footage_lengths: dict[str, Seconds],
    checks: CheckSettings,
    *,
    song_parts: Sequence[SongPart],
    unused_moments: Sequence[UnusedMoment],
    hits: Sequence[Seconds] = (),
    beats: Sequence[Seconds] = (),
    reference: ReferenceCheck | None = None,
    clip_names: Mapping[str, str] | None = None,
    landings: Landings | None = None,
    scenes_may_return: bool = False,
) -> list[CheckEntry]:
    borders, joined = _joined_shots(cut, fps, footage_lengths)
    starts = [border / fps for border in borders[:-1]]
    used = _transitions_used(cut.clips, joined, borders, fps)
    found = [
        *_no_look(cut, borders[-1] / fps),
        *(
            []
            if reference
            else _plain_runs(cut, borders, joined, fps, checks.plain_joins)
        ),
        *(
            []
            if reference
            else _off_beat_cuts(cut, borders, fps, beats, checks.off_beat_cuts)
        ),
        *_hits_alone(cut, borders, joined, fps, hits, beats, checks.hits_alone),
        *_even_pace(song_parts, checks.even_pace),
        *_clip_returns(cut.clips, starts, checks.clip_returns, clip_names or {}),
        *_pieces_off_hit(landings),
        *_unused(unused_moments),
        *_too_many_kinds(used, checks.transition_kinds),
        *([] if reference else _overused(used, checks.transition_uses)),
        *_uneven(used),
        *(
            _repeats_of_its_own(cut, starts, fps, reference, checks)
            if scenes_may_return
            else []
        ),
    ]
    return _no_more_than_fit(found)


def _joined_shots(
    cut: Revision, fps: float, footage_lengths: dict[str, Seconds]
) -> tuple[list[int], dict[int, Joined]]:
    counts, borders = shot_frames(cut.clips, fps)
    joined, _ = plan(cut.clips, counts, fps, footage_lengths)
    return borders, joined


def _no_more_than_fit(found: list[CheckEntry]) -> list[CheckEntry]:
    if len(found) <= MOST_ENTRIES:
        return found
    rest = len(found) - MOST_ENTRIES + 1
    return [
        *found[: MOST_ENTRIES - 1],
        _entry("more", f"{rest} more entries are not listed."),
    ]


def _comment(cut: Revision, comment: dict[str, Any]) -> CheckEntry:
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


def _not_vetted(vetted: Sequence[Vetted]) -> Iterator[CheckEntry]:
    ids = [each.place.id for each in vetted if each.verdict is None]
    if not ids:
        return
    noun = "place" if len(ids) == 1 else "places"
    yield _entry(
        "not_vetted",
        _naming_what_fits(
            lambda named: (
                f"{len(ids)} {noun} nobody has looked at: {named}. Run pmag vet."
            ),
            ids,
        ),
    )


def _naming_what_fits(detail: Callable[..., str], *lists: Sequence[str]) -> str:
    most = max(map(len, lists))
    while True:
        text = detail(*(_first_named(names, most) for names in lists))
        if most == 1 or _json_characters(text) <= DETAIL_JSON_CHARACTERS:
            return text
        most -= 1


def _first_named(names: Sequence[str], most: int) -> str:
    more = f" and {len(names) - most} more" if most < len(names) else ""
    return f"{', '.join(names[:most])}{more}"


def _vetted_bad(vetted: Sequence[Vetted]) -> Iterator[CheckEntry]:
    for place, _, verdict in vetted:
        if verdict and not verdict.good:
            yield _entry(
                "vetted_bad",
                f"{place.id} was judged bad: {verdict.seen}",
                place.at,
                place.shots,
            )


def reference_entries(
    check: ReferenceCheck | None, checks: CheckSettings
) -> list[CheckEntry]:
    if not check:
        return []
    found = [_cuts_entry(check, checks.reference_cuts)]
    if check.words and check.words.matched >= 2:
        found += [
            reference_words_entry(check),
            _left_out_entry(check.name, check.words.left_out),
            _place_entry(check.name, check.words.place, checks),
            _ink_entry(check.name, check.words.ink),
        ]
    return [each for each in found if each]


def _cuts_entry(check: ReferenceCheck, allowed: Seconds) -> CheckEntry | None:
    cuts = check.cuts
    if not cuts or not (cuts.missing or cuts.extra):
        return None
    detail = (
        f"{len(cuts.missing)} of {cuts.matched + len(cuts.missing)} cuts of {check.name} "
        f"have no cut in the draft within {allowed:g} s, {len(cuts.extra)} extra"
    )
    worst = max(
        check.runs or [],
        key=lambda run: _missing_in(run, cuts.missing),
        default=None,
    )
    if worst is None or not _missing_in(worst, cuts.missing):
        return _entry("reference_cuts", detail)
    detail += (
        f"; most in {worst.start:.2f}-{worst.end:.2f} s: {worst.reference.shots} shots "
        f"there, {worst.draft.shots} in the draft"
    )
    return _entry("reference_cuts", detail, worst.start)


def _missing_in(run: RunCompared, missing: Sequence[Seconds]) -> int:
    return sum(run.start <= at < run.end for at in missing)


def _left_out_entry(name: str, words: Sequence[str]) -> CheckEntry | None:
    if not words:
        return None
    detail = (
        f"{len(words)} words of {name} that the draft doesn't show, or that can't be "
        f"read in it: {', '.join(words)}"
    )
    return _entry("reference_left_out", detail)


def _place_entry(
    name: str, places: Places | None, checks: CheckSettings
) -> CheckEntry | None:
    if not places:
        return None
    theirs, ours = places.reference, places.draft
    moved = round(max(abs(ours.x - theirs.x), abs(ours.y - theirs.y)), 3)
    resized = round(abs(ours.height - theirs.height), 3)
    allowed_resize = round(checks.reference_size * theirs.height, 3)
    if moved <= checks.reference_place and resized <= allowed_resize:
        return None
    there, here = (f"{p.x:g}, {p.y:g}, {p.height:g}" for p in (theirs, ours))
    detail = (
        f"captions not where or as large as in {name} (x, y, height): {there} there, "
        f"{here} in the draft"
    )
    return _entry("reference_place", detail)


def _ink_entry(name: str, inks: Inks | None) -> CheckEntry | None:
    if not inks or not inks.reference or not inks.draft:
        return None
    if inks.reference.kind == inks.draft.kind:
        return None
    theirs, ours = map(_ink_said, (inks.reference, inks.draft))
    return _entry("reference_ink", f"the words of {name} {theirs}; the draft's {ours}")


def _ink_said(ink: Ink) -> str:
    return {
        "inverts": f"invert what is behind them (text colour {ink.colour}, "
        "blend difference)",
        "see_through": "let the picture through",
        "solid": f"are solid {ink.colour}",
    }[ink.kind]


def reference_words_entry(check: ReferenceCheck | None) -> CheckEntry | None:
    if not check or not check.words or check.words.matched < 2 or not check.words.off:
        return None
    off = sorted(check.words.off, key=lambda each: -abs(_worst_of(each)[1]))
    head = (
        f"{len(off)} of {check.words.matched} words shown off the times of {check.name}"
    )
    named = [
        f"{each.word}{ends} {by:+g} s" for each in off for ends, by in [_worst_of(each)]
    ]
    kept = len(named)
    while kept > 1 and _json_characters(f"{head}: {', '.join(named[:kept])}") > (
        DETAIL_JSON_CHARACTERS
    ):
        kept -= 1
    return _entry("reference_words", f"{head}: {', '.join(named[:kept])}", off[0].draft)


def _worst_of(word: WordOff) -> tuple[str, Seconds]:
    if word.until is not None and abs(word.until) > abs(word.off):
        return " ends", word.until
    return "", word.off


def _sounds_off(levels: Sequence[SoundLevel]) -> Iterator[CheckEntry]:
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


def _song_near_voices(
    levels: Sequence[VoiceLevel], wanted: float
) -> Iterator[CheckEntry]:
    near = [each for each in levels if each.problem]
    if not near:
        return
    first = min(near, key=lambda level: level.at)
    named = first.sound or f"shot {first.shot}"
    if len(near) > 1:
        named = f"{len(near)} voices"
    worst = min(each.over_song for each in near)
    yield _entry(
        "song_near_voice",
        f"{named}: the song is near the words, over_song {worst:g} dB at worst, "
        f"{wanted:g} wanted. Lower it there or raise the voice (clip-sound.md), or "
        "say why.",
        first.at,
        sorted({each.shot for each in near if each.shot is not None}),
    )


def _over_a_frame(fps: float) -> Seconds:
    return 1 / fps + ROUNDED_TIME_SECONDS


def _missed_changes(
    parts: Sequence[SongPart],
    borders: list[int],
    joined: dict[int, Joined],
    beat: Seconds,
    fps: float,
) -> Iterator[CheckEntry]:
    a_frame = _over_a_frame(fps)
    last_beat_starts = borders[-1] / fps - beat - ROUNDED_TIME_SECONDS
    in_transition = _transition_frames(borders, joined)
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


def _hits_alone(
    cut: Revision,
    borders: Sequence[int],
    joined: dict[int, Joined],
    fps: float,
    hits: Sequence[Seconds],
    beats: Sequence[Seconds],
    most: int,
) -> Iterator[CheckEntry]:
    a_frame = _over_a_frame(fps)
    marks = sorted(_starts_and_ends_on_screen(cut, borders, joined, fps))
    for start, end in pairwise(marks):
        alone = [at for at in hits if start + a_frame < at < end - a_frame]
        if len(alone) > most:
            yield _entry(
                "hits_alone",
                _hits_told_apart(alone, beats),
                alone[0],
                [bisect_right(borders[:-1], frame_at(alone[0], fps))],
            )


def _hits_told_apart(hits: Sequence[Seconds], beats: Sequence[Seconds]) -> str:
    between = [at for at in hits if falls_between_beats(at, beats)]
    others = [at for at in hits if at not in between]

    def detail(named: str, named_between: str) -> str:
        text = f"{len(hits)} song hits in a row with no cut and nothing landing or "
        text += "leaving"
        if others:
            text += f": {named}"
        if between:
            text += f". Between beats, so an accent and not a cut: {named_between}"
        return text

    return _naming_what_fits(detail, _as_times(others), _as_times(between))


def _off_beat_cuts(
    cut: Revision,
    borders: Sequence[int],
    fps: float,
    beats: Sequence[Seconds],
    most: int,
) -> Iterator[CheckEntry]:
    cuts = {
        shot: borders[shot - 1] / fps
        for shot, (clip, later) in enumerate(pairwise(cut.clips), start=2)
        if not footage_runs_on(clip, later)
    }
    song_heard_from = cut.settings.song.delay
    off = {
        shot: at
        for shot, at in cuts.items()
        if at > song_heard_from and falls_between_beats(at, beats)
    }
    if len(off) <= most:
        return
    times = list(off.values())
    detail = _naming_what_fits(
        lambda named: (
            f"{len(off)} of {len(cuts)} cuts fall between two beats, where they feel "
            f"early: {named}"
        ),
        _as_times(times),
    )
    yield _entry("off_beat_cuts", detail, times[0], list(off))


def _as_times(times: Sequence[Seconds]) -> list[str]:
    return [f"{time:.2f}" for time in times]


def _starts_and_ends_on_screen(
    cut: Revision,
    borders: Sequence[int],
    joined: dict[int, Joined],
    fps: float,
) -> set[Seconds]:
    cells = [cell for collage in cut.collages for cell in collage.cells]
    times = [
        *(border / fps for border in borders),
        *(
            frame / fps
            for frames in _transition_frames(borders, joined)
            for frame in (frames.start, frames.stop)
        ),
        *(at for use in cut.effects for at in (use.from_, use.to)),
        *(at for inset in cut.insets for at in (inset.from_, inset.to)),
        *(at for collage in cut.collages for at in (collage.from_, collage.to)),
        *(cell.lands for cell in cells),
        *(cell.until for cell in cells if cell.until is not None),
    ]
    return {at for at in times if at <= borders[-1] / fps}


def _transition_frames(
    borders: Sequence[int], joined: dict[int, Joined]
) -> list[range]:
    return [
        range(first, first + window.frames)
        for border, window in joined.items()
        for first in [borders[border + 1] - window.before]
    ]


def _plain_runs(
    cut: Revision,
    borders: Sequence[int],
    joined: dict[int, Joined],
    fps: float,
    most: int,
) -> Iterator[CheckEntry]:
    plain = [
        number not in joined
        and clip.file != later.file
        and not _drawn_at(cut, borders[number + 1] / fps, fps)
        for number, (clip, later) in enumerate(pairwise(cut.clips))
    ]
    for shots in shots_in_long_runs(plain, most):
        yield _entry(
            "plain_run",
            f"{len(shots)} shots in a row with only plain cuts.",
            borders[shots[0]] / fps,
            shots,
        )


def shots_in_long_runs(
    plain_joins: Sequence[bool], most: int
) -> Iterator[list[ShotNumber]]:
    for is_plain, run in groupby(range(len(plain_joins)), key=plain_joins.__getitem__):
        joins = list(run)
        if is_plain and len(joins) > most:
            yield [joins[0] + 1, *(join + 2 for join in joins)]


def _drawn_at(cut: Revision, at: Seconds, fps: float) -> bool:
    shown = [
        *((inset.from_, inset.to) for inset in cut.insets),
        *((collage.from_, collage.to) for collage in cut.collages),
        *((use.from_, use.to) for use in cut.effects if use.effect in DRAWN_OVER_A_CUT),
    ]
    a_frame = _over_a_frame(fps)
    return any(start < at + a_frame and end > at - a_frame for start, end in shown)


def _even_pace(
    parts: Sequence[SongPart], least_difference: float
) -> Iterator[CheckEntry]:
    averages = [part.average for part in parts if part.average and part.shots >= 2]
    if len(averages) < 2:
        return
    shortest, longest = min(averages), max(averages)
    if longest - shortest < least_difference * longest:
        yield _entry(
            "even_pace",
            f"The {len(averages)} parts of the song with two shots or more average "
            f"{shortest:g} to {longest:g} s a shot, less than "
            f"{least_difference * longest:.2g} s apart.",
        )


def _looped_spans(
    reference: ReferenceCheck | None, early: Seconds
) -> list[tuple[Seconds, Seconds]]:
    return [
        (run.start - early, run.end - early)
        for run in (reference.runs or [] if reference else [])
        if len(set(run.reference.clips)) < len(run.reference.clips)
    ]


def _no_look(cut: Revision, reel_length: Seconds) -> Iterator[CheckEntry]:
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


def _darker(measured: Brightness | None, most: float) -> Iterator[CheckEntry]:
    if measured and measured.draft < measured.ungraded * (1 - most):
        yield _entry(
            "darker",
            f"The draft's light averages {measured.draft:.2f} of 1, and without its "
            f"grading {measured.ungraded:.2f}. Lift it, or say why it is meant to be darker.",
        )


def _piece_jumps(landings: Landings | None, most: float) -> Iterator[CheckEntry]:
    for each in landings.arrivals if landings else []:
        if each.same_picture is False:
            yield _entry(
                "piece_jumps",
                f"Inset {each.inset} shows another picture than shot {each.shot} when "
                "it arrives. Fix: give both the same in, crops, moves and grade",
                each.at,
                [each.shot],
            )
        elif each.share is not None and each.share > most:
            yield _entry(
                "piece_jumps",
                f"Inset {each.inset} moves {_moved(each)} when shot {each.shot} "
                f"arrives. Fix: pmag edit join {each.shot - 1} sets the clip time so it "
                "doesn't, or give both the same in, crops and moves",
                each.at,
                [each.shot],
            )


def _moved(arrival: Arrival) -> str:
    assert arrival.dx is not None and arrival.dy is not None
    ways = (
        (arrival.dx, "right" if arrival.dx > 0 else "left"),
        (arrival.dy, "down" if arrival.dy > 0 else "up"),
    )
    return and_joined([f"{abs(by):g} px {way}" for by, way in ways if by])


def _pieces_unseen(landings: Landings | None) -> Iterator[CheckEntry]:
    for each in landings.landings if landings else []:
        if each.seen is False:
            yield _entry(
                "piece_unseen",
                f"Nothing seems to change as inset {each.inset} lands here. Fix: land "
                "it where its picture differs from what is under it, or flash it",
                each.at,
            )


def _pieces_off_hit(landings: Landings | None) -> Iterator[CheckEntry]:
    if not landings:
        return
    for landing in landings.landings:
        if _is_off_hit(landing):
            yield _off_hit_entry(f"Inset {landing.inset} lands", "its lands", landing)
    for arrival in landings.arrivals:
        if _is_off_hit(arrival):
            yield _off_hit_entry(f"Shot {arrival.shot} arrives", "the cut", arrival)


def _is_off_hit(event: Landing | Arrival) -> bool:
    return (
        event.judged
        and event.off_by is not None
        and abs(event.off_by) > ON_BEAT_SECONDS
    )


def _off_hit_entry(what: str, moved: str, event: Landing | Arrival) -> CheckEntry:
    assert event.off_by is not None and event.hit is not None
    side = "before" if event.off_by < 0 else "after"
    return _entry(
        "piece_off_hit",
        f"{what} {abs(event.off_by):.2f} s {side} the hit. Fix: move {moved} to "
        f"{event.hit:.2f} s, or a little before",
        event.at,
    )


def _graded_for_a_look(grade: Grade) -> bool:
    return grade.model_dump(exclude=WHITE_BALANCE) != Grade().model_dump(
        exclude=WHITE_BALANCE
    )


def _chose_a_look(settings: ProjectSettings) -> bool:
    look = settings.look
    if look.preset is None or look.strength == 0:
        return False
    return look != _built_in_vibe_look(settings.vibe)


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


def _repeats_of_its_own(
    cut: Revision,
    starts: list[Seconds],
    fps: float,
    reference: ReferenceCheck | None,
    checks: CheckSettings,
) -> Iterator[CheckEntry]:
    looped = _looped_spans(reference, checks.reference_cuts)
    return _repeated(cut.clips, starts, fps, looped)


def _repeated(
    clips: list[Clip],
    starts: list[Seconds],
    fps: float,
    looped: Sequence[tuple[Seconds, Seconds]],
) -> Iterator[CheckEntry]:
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
        start_on_reel = starts[number - 1]
        if shared and not any(a <= start_on_reel < b for a, b in looped):
            shots = [*shared, number]
            yield _entry(
                "repeated",
                f"Shots {and_joined(shots)} show {_covered(shared.values()):.2g} s of the same "
                "footage.",
                start_on_reel,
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
) -> Iterator[CheckEntry]:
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
        lambda named: f"{counted} shown more than {most} {times}: {named}.",
        [f"{names.get(file, file)} {len(runs)}" for file, runs in often],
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


def _unused(moments: Sequence[UnusedMoment]) -> Iterator[CheckEntry]:
    if moments:
        ids = ", ".join(moment.id for moment in moments)
        yield _entry(
            "unused_moments",
            f"Checked moments that no shot shows: {len(moments)}: {ids}.",
        )


def kind_of(then: transitions.Then) -> str:
    if then.transition == "reveal":
        return str(then.settings["matte"]["matte"])
    return then.transition


def _transitions_used(
    clips: list[Clip], joined: dict[int, Joined], borders: list[int], fps: float
) -> dict[str, list[TransitionUse]]:
    used: dict[str, list[TransitionUse]] = {}
    for border, window in joined.items():
        then = clips[border].then
        kind, settings = kind_of(then), then.settings
        check = transitions.check
        if then.transition == "reveal":
            settings = settings["matte"].get("settings", {})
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


def _too_many_kinds(
    used: dict[str, list[TransitionUse]], most: int
) -> Iterator[CheckEntry]:
    if len(used) > most:
        yield _entry(
            "transitions",
            f"{len(used)} kinds of transition, more than {most}: {', '.join(used)}.",
            shots=sorted(each.number for uses in used.values() for each in uses),
        )


def _overused(used: dict[str, list[TransitionUse]], most: int) -> Iterator[CheckEntry]:
    for kind, uses in used.items():
        if kind not in transitions.SOFT_JOINS and len(uses) > most:
            yield _entry(
                "overused_transition",
                _uses_said(kind, uses),
                uses[most].at,
                [each.number for each in uses],
            )


def _uses_said(kind: str, uses: Sequence[TransitionUse]) -> str:
    return _naming_what_fits(
        lambda times: (
            f"The {kind} transition is used {len(uses)} times, at these seconds: {times}."
        ),
        _as_times([each.at for each in uses]),
    )


def _uneven(used: dict[str, list[TransitionUse]]) -> Iterator[CheckEntry]:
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
