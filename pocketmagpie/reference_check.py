from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import NamedTuple

import numpy as np
from pydantic import Field

from pocketmagpie.assemble import Revision
from pocketmagpie.effects.base import colour_channels
from pocketmagpie.ink import Ink, hex_colour
from pocketmagpie.reference import (
    HIDDEN_PLACE,
    Look,
    OnScreenText,
    Parts,
    ReferenceShot,
    Run,
    ShotSpan,
    clip_numbers,
    first_of_each_clip,
    look,
    measure,
    reference_path,
    runs,
    small_pictures,
    text_key,
)
from pocketmagpie.scan import Video, read_video
from pocketmagpie.song_place import SongPlace
from pocketmagpie.state import Folder, Seconds, State, folder_settings
from pocketmagpie.to_fix import kind_of
from pocketmagpie.windows import middle_frame, shot_frames

# A line that builds up can be unreadable for a couple of frames while a word arrives. The
# rounding is what two times read from the same frame can differ by.
TOUCHING_FRAMES = 2
ROUNDED_SECONDS: Seconds = 0.002


class WordOff(State):
    word: str
    reference: Seconds
    draft: Seconds
    off: Seconds
    until: Seconds | None


class Place(State):
    x: float
    y: float
    height: float


class Places(State):
    reference: Place
    draft: Place


class Inks(State):
    reference: Ink | None
    draft: Ink | None


class WordCheck(State):
    matched: int
    off: list[WordOff]
    left_out: list[str]
    added: list[str]
    place: Places | None
    ink: Inks | None = None


class Transitions(State):
    reference: dict[str, int] | None
    draft: dict[str, int]


class CutsCompared(State):
    matched: int
    missing: list[Seconds]
    extra: list[Seconds]


class RunSide(State):
    shots: int
    average_shot: Seconds | None
    clips: list[int]


class RunCompared(State):
    start: Seconds
    end: Seconds
    reference: RunSide
    draft: RunSide
    on_time: int


class Spread(State):
    median: float
    spread: float


class Looks(State):
    light: Spread
    contrast: Spread
    saturation: Spread
    warmth: Spread


class LookCompared(State):
    reference: Looks | None
    draft: Looks


class ReferenceCheck(State):
    name: str
    same_song: bool
    words: WordCheck | None
    transitions: Transitions
    missing: dict[str, str] = Field(default_factory=dict)
    sheets: list[str] = Field(default_factory=list)
    cuts: CutsCompared | None = None
    runs: list[RunCompared] | None = None
    look: LookCompared | None = None


class ShownWord(NamedTuple):
    word: str
    at: Seconds
    until: Seconds
    x: float
    y: float
    height: float
    ink: Ink | None = None


class Moment(NamedTuple):
    reel: Seconds
    word: str


class Compared(NamedTuple):
    check: ReferenceCheck
    reference: Path
    video: Video
    reference_reel: Seconds
    moments: list[Moment]


class WordReading(NamedTuple):
    stop_at: float | None = None
    why_skipped: str | None = None


READ_ALL_WORDS = WordReading()
MOVING_WORDS = (
    "{count} texts with moves were not compared. Most are signs, race numbers or clocks "
    "in the scene. If one is a caption, compare it by eye on the sheets."
)


def check_reference(
    folder: Folder,
    name: str,
    cut: Revision,
    draft: Path,
    fps: float,
    length: Seconds,
    starts_at: Seconds | None,
    reading: WordReading = READ_ALL_WORDS,
) -> Compared:
    path, video = reference_path(folder, name)
    settings = folder_settings(folder)
    parts = Parts(folder, path, reading.stop_at)
    song = parts.song(folder, cut.settings.song.reel_start, length)
    reference_reel = starts_at if starts_at is not None else song.reel if song else 0
    shots = parts.shots(video)
    missing: dict[str, str] = {}
    if not shots:
        missing["shots"] = parts.missing["shots"]
    lined_up = song is not None or starts_at is not None
    overlap = (max(0.0, reference_reel), min(length, reference_reel + video.duration))
    if lined_up and overlap[0] >= overlap[1]:
        missing["overlap"] = (
            f"The reference, placed at reel second {reference_reel:g}, doesn't overlap "
            f"the reel. Fix: give --from between {-video.duration:.2f} and {length:.2f}"
        )
        missing["words"] = missing["overlap"]
        lined_up = False
    elif not lined_up:
        missing["words"] = (
            f"{parts.missing['song']} Fix: give the reel second where the reference "
            f"starts, with pmag reference {name} --draft --from <seconds>"
        )
    drafted = read_video(draft)
    assert drafted
    theirs: list[ShownWord] = []
    words = None
    if lined_up and reading.why_skipped:
        missing["words"] = reading.why_skipped
    elif lined_up:
        read = _words_of_both(
            parts,
            video,
            shots,
            Parts(folder, draft, reading.stop_at),
            drafted,
            settings.reference.text_every,
        )
        if isinstance(read, str):
            missing["words"] = read
        else:
            if moving := sum(each.moves for texts in read for each in texts):
                missing["moving_words"] = MOVING_WORDS.format(count=moving)
            heard = song if starts_at is None else None
            placed = _on_the_reel(read[0], reference_reel, heard)
            theirs = shown_words(placed, length, video.fps)
            ours = shown_words(_on_the_reel(read[1], 0, None), length, drafted.fps)
            last_frame = (round(video.duration * video.fps) - 0.5) / video.fps
            words = compare_words(
                theirs,
                ours,
                settings.checks.reference_words,
                min(length, reference_reel + last_frame),
            )
    our_shots = _draft_shots(cut, fps)
    our_clips, our_looks = _seen_in_the_draft(draft, drafted, cut, fps)
    between_cuts = _from_cut_to_cut(shots, reference_reel)
    found_runs = runs(shots, video.fps, None)
    cuts = run_check = None
    if lined_up and shots:
        cuts = compare_cuts(
            between_cuts, our_shots, overlap, settings.checks.reference_cuts
        )
        run_check = compare_runs(
            found_runs, between_cuts, our_shots, our_clips, overlap, cuts.missing
        )
    check = ReferenceCheck(
        name=name,
        same_song=song is not None,
        words=words,
        transitions=Transitions(
            reference=_kinds_of_the_reference(shots) if shots else None,
            draft=dict(Counter(kind_of(clip.then) for clip in cut.clips[:-1])),
        ),
        missing=missing,
        cuts=cuts,
        runs=run_check,
        look=LookCompared(
            reference=_looks([shot.look for shot in shots]) if shots else None,
            draft=_looks(our_looks),
        ),
    )
    moments = _word_moments(theirs, length)
    moments += _run_moments(found_runs, between_cuts, length)
    return Compared(check, path, video, reference_reel, moments)


def _words_of_both(
    parts: Parts,
    video: Video,
    shots: Sequence[ReferenceShot],
    draft_parts: Parts,
    drafted: Video,
    every: Seconds,
) -> tuple[list[OnScreenText], list[OnScreenText]] | str:
    read = parts.text(video, every, shots)
    if read is None:
        return parts.missing["text"]
    ours = draft_parts.text(drafted, every, draft_parts.shots(drafted))
    if ours is None:
        return draft_parts.missing["text"]
    return read, ours


def _from_cut_to_cut(
    shots: Sequence[ReferenceShot], reference_reel: Seconds
) -> list[ShotSpan]:
    if not shots:
        return []
    middles = [(s.then.start + s.then.end) / 2 for s in shots if s.then]
    edges = [
        round(at + reference_reel, 3)
        for at in (shots[0].start, *middles, shots[-1].end)
    ]
    return [ShotSpan(a, b, b - a) for a, b in pairwise(edges)]


def _seen_in_the_draft(
    draft: Path, video: Video, cut: Revision, fps: float
) -> tuple[list[int], list[Look]]:
    pictures = small_pictures(draft, video)
    measures = measure(pictures)
    _, borders = shot_frames(cut.clips, fps)
    spans = list(pairwise(borders))
    clips = clip_numbers(measures.grey[:, *measures.box], spans)
    last = len(pictures) - 1
    looks = [
        look(pictures, min(first, last), max(stop, min(first, last) + 1))
        for first, stop in spans
    ]
    return clips, looks


def _looks(looks: Sequence[Look]) -> Looks:
    return Looks(
        **{
            name: _spread([getattr(each, name) for each in looks])
            for name in Looks.model_fields
        }
    )


def _spread(values: Sequence[float]) -> Spread:
    low, middle, high = np.percentile(values, [25, 50, 75])
    return Spread(median=round(float(middle), 3), spread=round(float(high - low), 3))


def compare_cuts(
    theirs: Sequence[ShotSpan],
    ours: Sequence[ShotSpan],
    overlap: tuple[Seconds, Seconds],
    allowed: Seconds,
) -> CutsCompared:
    reference, draft = _cut_times(theirs, overlap), _cut_times(ours, overlap)

    def apart(a: int, b: int) -> Seconds | None:
        off = abs(reference[a] - draft[b])
        return off if off <= allowed + ROUNDED_SECONDS else None

    pairs = _paired(len(reference), len(draft), apart)
    paired_theirs = {a for a, _ in pairs}
    paired_ours = {b for _, b in pairs}
    return CutsCompared(
        matched=len(pairs),
        missing=[at for n, at in enumerate(reference) if n not in paired_theirs],
        extra=[at for n, at in enumerate(draft) if n not in paired_ours],
    )


def _cut_times(
    shots: Sequence[ShotSpan], overlap: tuple[Seconds, Seconds]
) -> list[Seconds]:
    first, end = overlap
    return [at for s in shots[1:] if first < (at := round(s.start, 3)) < end]


def compare_runs(
    found: Sequence[Run],
    theirs: Sequence[ShotSpan],
    ours: Sequence[ShotSpan],
    our_clips: Sequence[int],
    overlap: tuple[Seconds, Seconds],
    missing: Sequence[Seconds],
) -> list[RunCompared]:
    cuts = _cut_times(theirs, overlap)
    compared = []
    for run in found:
        shots = theirs[run.first_shot - 1 : run.first_shot - 1 + run.shots]
        start = round(max(shots[0].start, overlap[0]), 3)
        end = round(min(shots[-1].end, overlap[1]), 3)
        if start >= end:
            continue
        compared.append(
            RunCompared(
                start=start,
                end=end,
                reference=_run_side(shots, run.clips, overlap, start, end),
                draft=_run_side(ours, our_clips, overlap, start, end),
                on_time=sum(start <= at < end and at not in missing for at in cuts),
            )
        )
    return compared


def _run_side(
    shots: Sequence[ShotSpan],
    clips: Sequence[int],
    overlap: tuple[Seconds, Seconds],
    start: Seconds,
    end: Seconds,
) -> RunSide:
    inside = []
    for shot, clip in zip(shots, clips, strict=True):
        first, stop = max(shot.start, overlap[0]), min(shot.end, overlap[1])
        if first < stop and start <= (first + stop) / 2 < end:
            inside.append((stop - first, clip))
    lengths = [length for length, _ in inside]
    return RunSide(
        shots=len(inside),
        average_shot=round(sum(lengths) / len(lengths), 3) if lengths else None,
        clips=[clip for _, clip in inside],
    )


def _run_moments(
    found: Sequence[Run], shots: Sequence[ShotSpan], length: Seconds
) -> list[Moment]:
    moments = []
    for run in found:
        for place in first_of_each_clip(run.clips):
            shot = shots[run.first_shot - 1 + place]
            first, end = max(shot.start, 0), min(shot.end, length)
            if first < end:
                moments.append(Moment((first + end) / 2, ""))
    return moments


def _on_the_reel(
    texts: Sequence[OnScreenText], reference_reel: Seconds, heard: SongPlace | None
) -> list[OnScreenText]:
    found = []
    for each in texts:
        if each.moves:
            continue
        start = max(each.start, round(-reference_reel, 3))
        if each.end > start and (heard is None or heard.start <= start < heard.end):
            update = {"start": start, "reel": round(start + reference_reel, 3)}
            found.append(each.model_copy(update=update))
    return found


def shown_words(
    texts: Sequence[OnScreenText], length: Seconds, fps: float
) -> list[ShownWord]:
    gap = TOUCHING_FRAMES / fps + ROUNDED_SECONDS
    found = []
    spans = sorted(
        (each for each in texts if each.text != HIDDEN_PLACE),
        key=lambda each: (each.start, each.y, each.x),
    )
    for span in spans:
        for word in _new_words(span, spans, gap):
            if span.reel is not None and span.reel < length:
                until = _carried_until(word, span, spans, gap) + span.reel - span.start
                found.append(
                    ShownWord(
                        word,
                        span.reel,
                        round(until, 3),
                        span.x,
                        span.y,
                        span.height,
                        span.ink,
                    )
                )
    return found


def _new_words(
    span: OnScreenText, spans: Sequence[OnScreenText], gap: Seconds
) -> Iterator[str]:
    showing = Counter(
        text_key(word)
        for other in spans
        if other.start < span.start <= other.end + gap
        for word in other.text.split()
    )
    for word in span.text.split():
        if showing[text_key(word)]:
            showing[text_key(word)] -= 1
        else:
            yield word


# A line that builds up is read as a new text with each word, so the earlier words
# stay up in the texts that follow.
def _carried_until(
    word: str, span: OnScreenText, spans: Sequence[OnScreenText], gap: Seconds
) -> Seconds:
    key, end = text_key(word), span.end
    for other in spans:
        touches = other.start <= end + gap and other.end > end
        if touches and key in map(text_key, other.text.split()):
            end = other.end
    return end


def compare_words(
    theirs: Sequence[ShownWord],
    ours: Sequence[ShownWord],
    allowed: Seconds,
    length: Seconds,
) -> WordCheck:
    def apart(a: int, b: int) -> Seconds | None:
        if text_key(theirs[a].word) != text_key(ours[b].word):
            return None
        return abs(theirs[a].at - ours[b].at)

    pairs = _paired(len(theirs), len(ours), apart)
    matched = [(theirs[a], ours[b]) for a, b in pairs]
    off = [_word_off(their, our, length) for their, our in matched]
    paired_theirs = {a for a, _ in pairs}
    paired_ours = {b for _, b in pairs}
    return WordCheck(
        matched=len(matched),
        off=[
            each
            for each in off
            if abs(each.off) > allowed
            or (each.until is not None and abs(each.until) > allowed)
        ],
        left_out=[w.word for n, w in enumerate(theirs) if n not in paired_theirs],
        added=[w.word for n, w in enumerate(ours) if n not in paired_ours],
        place=Places(
            reference=_median_place([their for their, _ in matched]),
            draft=_median_place([our for _, our in matched]),
        )
        if matched
        else None,
        ink=Inks(
            reference=_usual_ink([their for their, _ in matched]),
            draft=_usual_ink([our for _, our in matched]),
        )
        if matched
        else None,
    )


# The most pairs in the same order, and of those pairings the one nearest in time: a
# word that is sung again is not paired with an earlier time it was sung.
def _paired(
    theirs: int, ours: int, apart: Callable[[int, int], Seconds | None]
) -> list[tuple[int, int]]:
    best = [[(0, 0.0)] * (ours + 1) for _ in range(theirs + 1)]

    def together(a: int, b: int) -> tuple[int, float] | None:
        off = apart(a, b)
        if off is None:
            return None
        count, nearness = best[a + 1][b + 1]
        return count + 1, nearness - off

    for a in reversed(range(theirs)):
        for b in reversed(range(ours)):
            without = max(best[a + 1][b], best[a][b + 1])
            best[a][b] = max(without, together(a, b) or without)
    pairs = []
    a = b = 0
    while a < theirs and b < ours:
        if together(a, b) == best[a][b]:
            pairs.append((a, b))
            a, b = a + 1, b + 1
        elif best[a + 1][b] == best[a][b]:
            a += 1
        else:
            b += 1
    return pairs


def _word_off(theirs: ShownWord, ours: ShownWord, length: Seconds) -> WordOff:
    judged = theirs.until <= length
    return WordOff(
        word=theirs.word,
        reference=theirs.at,
        draft=ours.at,
        off=round(ours.at - theirs.at, 3),
        until=round(ours.until - theirs.until, 3) if judged else None,
    )


def _median_place(words: Sequence[ShownWord]) -> Place:
    return Place(
        x=round(median(each.x for each in words), 3),
        y=round(median(each.y for each in words), 3),
        height=round(median(each.height for each in words), 3),
    )


def _usual_ink(words: Sequence[ShownWord]) -> Ink | None:
    inks = [each.ink for each in words if each.ink]
    if not inks:
        return None
    kind = Counter(ink.kind for ink in inks).most_common(1)[0][0]
    colours = [
        colour_channels(ink.colour) for ink in inks if ink.kind == kind and ink.colour
    ]
    colour = hex_colour(np.median(colours, axis=0)) if colours else None
    return Ink(kind=kind, colour=colour)


def _word_moments(words: Sequence[ShownWord], length: Seconds) -> list[Moment]:
    return sorted(
        Moment(reel, each.word)
        for each in words
        for reel in (each.at, (each.at + min(each.until, length)) / 2)
    )


def _draft_shots(cut: Revision, fps: float) -> list[ShotSpan]:
    _, borders = shot_frames(cut.clips, fps)
    edges = [
        borders[0],
        *(
            middle_frame(clip.then, border, fps)
            for clip, border in zip(cut.clips[:-1], borders[1:-1], strict=True)
        ),
        borders[-1],
    ]
    return [
        ShotSpan(first / fps, stop / fps, (stop - first) / fps)
        for first, stop in pairwise(edges)
    ]


def _kinds_of_the_reference(shots: Sequence[ReferenceShot]) -> dict[str, int]:
    return dict(Counter(shot.then.kind for shot in shots if shot.then))
