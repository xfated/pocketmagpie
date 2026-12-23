from collections import Counter
from collections.abc import Iterator, Sequence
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
)
from pocketmagpie.scan import Video, read_video
from pocketmagpie.song_place import SongPlace
from pocketmagpie.state import Folder, Seconds, State, folder_settings
from pocketmagpie.to_fix import kind_of
from pocketmagpie.windows import shot_frames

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
    reference: PaceSide | None
    draft: PaceSide


class Transitions(State):
    reference: dict[str, int] | None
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
    reference_reel: Seconds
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
    song = parts.song(folder, cut.settings.song.reel_start, length)
    reference_reel = starts_at if starts_at is not None else song.reel if song else 0
    shots = parts.shots(video, settings.reference)
    missing: dict[str, str] = {}
    if not shots:
        missing["shots"] = parts.missing["shots"]
    theirs: list[ShownWord] = []
    words = None
    if song is None and starts_at is None:
        missing["words"] = (
            f"{parts.missing['song']} Fix: give the reel second where the reference "
            f"starts, with pmag reference {name} --draft --from <seconds>"
        )
    else:
        every = settings.reference.text_every
        drafted = read_video(draft)
        assert drafted
        draft_parts = Parts(folder, draft)
        read = parts.text(video, every)
        ours = None if read is None else draft_parts.text(drafted, every)
        if read is None or ours is None:
            missing["words"] = parts.missing.get("text") or draft_parts.missing["text"]
        else:
            heard = song if starts_at is None else None
            theirs = shown_words(
                _on_the_reel(read, reference_reel, heard), length, video.fps
            )
            last_frame = (round(video.duration * video.fps) - 0.5) / video.fps
            words = compare_words(
                theirs,
                shown_words(_on_the_reel(ours, 0, None), length, drafted.fps),
                settings.checks.reference_words,
                min(length, reference_reel + last_frame),
            )
    moved = [
        ShotSpan(s.start + reference_reel, s.end + reference_reel, s.length)
        for s in shots
    ]
    check = ReferenceCheck(
        name=name,
        same_song=song is not None,
        words=words,
        pace=pace_side_by_side(
            moved or None,
            _draft_shots(cut, fps),
            length,
            settings.reference.pace_seconds,
        ),
        transitions=Transitions(
            reference=_kinds_of_the_reference(shots) if shots else None,
            draft=dict(Counter(kind_of(clip.then) for clip in cut.clips[:-1])),
        ),
        missing=missing,
    )
    moments = _word_moments(theirs, length) or _shot_moments(moved, length)
    return Compared(check, path, video, reference_reel, moments)


def _on_the_reel(
    texts: Sequence[OnScreenText], reference_reel: Seconds, heard: SongPlace | None
) -> list[OnScreenText]:
    found = []
    for each in texts:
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
    pairs = _paired(theirs, ours)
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
    )


# The most words in the same order, and of those pairings the one nearest in time: a
# word that is sung again is not paired with an earlier time it was sung.
def _paired(
    theirs: Sequence[ShownWord], ours: Sequence[ShownWord]
) -> list[tuple[int, int]]:
    best = [[(0, 0.0)] * (len(ours) + 1) for _ in range(len(theirs) + 1)]

    def together(a: int, b: int) -> tuple[int, float] | None:
        if text_key(theirs[a].word) != text_key(ours[b].word):
            return None
        count, nearness = best[a + 1][b + 1]
        return count + 1, nearness - abs(theirs[a].at - ours[b].at)

    for a in reversed(range(len(theirs))):
        for b in reversed(range(len(ours))):
            apart = max(best[a + 1][b], best[a][b + 1])
            best[a][b] = max(apart, together(a, b) or apart)
    pairs = []
    a = b = 0
    while a < len(theirs) and b < len(ours):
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


def _word_moments(words: Sequence[ShownWord], length: Seconds) -> list[Moment]:
    return sorted(
        Moment(reel, each.word)
        for each in words
        for reel in (each.at, (each.at + min(each.until, length)) / 2)
    )


def _shot_moments(shots: Sequence[ShotSpan], length: Seconds) -> list[Moment]:
    inside = ((max(shot.start, 0), min(shot.end, length)) for shot in shots)
    return [Moment((first + end) / 2, "") for first, end in inside if first < end]


def pace_side_by_side(
    theirs: Sequence[ShotSpan] | None,
    ours: Sequence[ShotSpan],
    length: Seconds,
    part: Seconds,
) -> list[PaceCompared]:
    found = pace(theirs or [], length, part)
    return [
        PaceCompared(
            start=our.start,
            end=our.end,
            reference=None
            if theirs is None
            else PaceSide(cuts=their.cuts, average_shot=their.average_shot),
            draft=PaceSide(cuts=our.cuts, average_shot=our.average_shot),
        )
        for their, our in zip(found, pace(ours, length, part), strict=True)
    ]


def _draft_shots(cut: Revision, fps: float) -> list[ShotSpan]:
    _, borders = shot_frames(cut.clips, fps)
    return [
        ShotSpan(first / fps, stop / fps, (stop - first) / fps)
        for first, stop in pairwise(borders)
    ]


def _kinds_of_the_reference(shots: Sequence[ReferenceShot]) -> dict[str, int]:
    return dict(Counter(shot.then.kind for shot in shots if shot.then))
