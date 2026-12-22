from collections import Counter
from collections.abc import Iterator, Sequence
from difflib import SequenceMatcher
from itertools import pairwise
from pathlib import Path
from statistics import median
from typing import NamedTuple

from pydantic import Field

from pocketmagpie.assemble import Revision
from pocketmagpie.reference import (
    HIDDEN_PLACE,
    OnScreenText,
    Parts,
    ReferenceShot,
    ShotSpan,
    pace,
    reference_path,
    text_key,
    with_reel_times,
)
from pocketmagpie.scan import Video, read_video
from pocketmagpie.state import Folder, Seconds, State, folder_settings
from pocketmagpie.to_fix import kind_of
from pocketmagpie.windows import shot_frames

# Two texts read from the same video frame can differ by this much after rounding.
TOUCHING_SECONDS: Seconds = 0.002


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


class WordCheck(State):
    matched: int
    off: list[WordOff]
    left_out: list[str]
    added: list[str]
    place: Places | None


class PaceSide(State):
    cuts: int
    average_shot: Seconds | None


class PaceCompared(State):
    start: Seconds
    end: Seconds
    reference: PaceSide
    draft: PaceSide


class Transitions(State):
    reference: dict[str, int]
    draft: dict[str, int]


class ReferenceCheck(State):
    name: str
    same_song: bool
    words: WordCheck | None
    pace: list[PaceCompared]
    transitions: Transitions
    missing: dict[str, str] = Field(default_factory=dict)
    sheets: list[str] = Field(default_factory=list)
    pairs_left_out: int = 0


class ShownWord(NamedTuple):
    word: str
    at: Seconds
    until: Seconds
    x: float
    y: float
    height: float


class Moment(NamedTuple):
    reel: Seconds
    word: str


class Compared(NamedTuple):
    check: ReferenceCheck
    reference: Path
    video: Video
    later: Seconds
    moments: list[Moment]


def check_reference(
    folder: Folder,
    name: str,
    cut: Revision,
    draft: Path,
    fps: float,
    length: Seconds,
    starts_at: Seconds | None,
) -> Compared:
    path, video = reference_path(folder, name)
    settings = folder_settings(folder)
    parts = Parts(folder, path)
    song = parts.song(folder, cut.settings.song.reel_start)
    later = starts_at if starts_at is not None else song.reel if song else 0
    shots = parts.shots(video, settings.reference)
    missing: dict[str, str] = {}
    theirs: list[ShownWord] = []
    words = None
    if song is None and starts_at is None:
        missing["words"] = (
            f"{parts.missing['song']} Fix: give the reel second where the reference "
            f"starts, with pmag reference {name} --draft --from <seconds>"
        )
    else:
        every = settings.reference.text_every
        read = parts.text(video, every)
        ours = None if read is None else _draft_texts(folder, draft, every, missing)
        if read is None:
            missing["words"] = parts.missing["text"]
        elif ours is not None:
            placed = (
                with_reel_times(read, song)
                if starts_at is None
                else _moved(read, starts_at)
            )
            theirs = shown_words(placed, length)
            words = compare_words(
                theirs,
                shown_words(ours, length),
                settings.checks.reference_words,
                length,
            )
    draft_shots = _draft_shots(cut, fps)
    moved = [ShotSpan(s.start + later, s.end + later, s.length) for s in shots]
    check = ReferenceCheck(
        name=name,
        same_song=song is not None,
        words=words,
        pace=pace_side_by_side(
            moved, draft_shots, length, settings.reference.pace_seconds
        ),
        transitions=Transitions(
            reference=_kinds_of_the_reference(shots),
            draft=dict(Counter(kind_of(clip.then) for clip in cut.clips[:-1])),
        ),
        missing=missing,
    )
    moments = _word_moments(theirs, length) or _shot_moments(moved, length)
    return Compared(check, path, video, later, moments)


def _draft_texts(
    folder: Folder, draft: Path, every: Seconds, missing: dict[str, str]
) -> list[OnScreenText] | None:
    video = read_video(draft)
    assert video
    parts = Parts(folder, draft)
    read = parts.text(video, every)
    if read is None:
        missing["words"] = parts.missing["text"]
        return None
    return _moved(read, 0)


def _moved(texts: Sequence[OnScreenText], later: Seconds) -> list[OnScreenText]:
    return [
        each.model_copy(update={"reel": reel if reel >= 0 else None})
        for each in texts
        for reel in [round(each.start + later, 3)]
    ]


def shown_words(texts: Sequence[OnScreenText], length: Seconds) -> list[ShownWord]:
    found = []
    spans = sorted(
        (each for each in texts if each.text != HIDDEN_PLACE),
        key=lambda each: (each.start, each.y, each.x),
    )
    for span in spans:
        for word in _new_words(span, spans):
            if span.reel is not None and span.reel < length:
                until = _carried_until(word, span, spans) + span.reel - span.start
                found.append(
                    ShownWord(
                        word,
                        span.reel,
                        round(until, 3),
                        span.x,
                        span.y,
                        span.height,
                    )
                )
    return found


def _new_words(span: OnScreenText, spans: Sequence[OnScreenText]) -> Iterator[str]:
    showing = Counter(
        text_key(word)
        for other in spans
        if other.start < span.start <= other.end + TOUCHING_SECONDS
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
    word: str, span: OnScreenText, spans: Sequence[OnScreenText]
) -> Seconds:
    key, end = text_key(word), span.end
    for other in spans:
        touches = other.start <= end + TOUCHING_SECONDS and other.end > end
        if touches and key in map(text_key, other.text.split()):
            end = other.end
    return end


def compare_words(
    theirs: Sequence[ShownWord],
    ours: Sequence[ShownWord],
    allowed: Seconds,
    length: Seconds,
) -> WordCheck:
    pairs = SequenceMatcher(
        None,
        [text_key(each.word) for each in theirs],
        [text_key(each.word) for each in ours],
        autojunk=False,
    ).get_matching_blocks()
    matched = [
        (theirs[a + n], ours[b + n]) for a, b, size in pairs for n in range(size)
    ]
    off = [_word_off(their, our, length) for their, our in matched]
    paired_theirs = {a + n for a, _, size in pairs for n in range(size)}
    paired_ours = {b + n for _, b, size in pairs for n in range(size)}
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
    )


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


def _word_moments(words: Sequence[ShownWord], length: Seconds) -> list[Moment]:
    return sorted(
        Moment(reel, each.word)
        for each in words
        for reel in (each.at, (each.at + min(each.until, length)) / 2)
    )


def _shot_moments(shots: Sequence[ShotSpan], length: Seconds) -> list[Moment]:
    middles = ((shot.start + shot.end) / 2 for shot in shots)
    return [Moment(reel, "") for reel in middles if 0 <= reel < length]


def pace_side_by_side(
    theirs: Sequence[ShotSpan],
    ours: Sequence[ShotSpan],
    length: Seconds,
    part: Seconds,
) -> list[PaceCompared]:
    return [
        PaceCompared(
            start=their.start,
            end=their.end,
            reference=PaceSide(cuts=their.cuts, average_shot=their.average_shot),
            draft=PaceSide(cuts=our.cuts, average_shot=our.average_shot),
        )
        for their, our in zip(
            pace(theirs, length, part), pace(ours, length, part), strict=True
        )
    ]


def _draft_shots(cut: Revision, fps: float) -> list[ShotSpan]:
    _, borders = shot_frames(cut.clips, fps)
    return [
        ShotSpan(first / fps, stop / fps, (stop - first) / fps)
        for first, stop in pairwise(borders)
    ]


def _kinds_of_the_reference(shots: Sequence[ReferenceShot]) -> dict[str, int]:
    return dict(Counter(shot.then.kind for shot in shots if shot.then))
