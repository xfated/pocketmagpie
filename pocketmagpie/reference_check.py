from collections import Counter
from collections.abc import Iterator, Sequence
from difflib import SequenceMatcher
from itertools import pairwise
from typing import Any, NamedTuple

from pocketmagpie import effects
from pocketmagpie.assemble import Revision
from pocketmagpie.effects.text import words_and_arrivals
from pocketmagpie.keys import Key
from pocketmagpie.notes import brief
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
from pocketmagpie.state import Folder, Seconds, State, UserError, folder_settings
from pocketmagpie.to_fix import kind_of
from pocketmagpie.windows import shot_frames

# Two texts read from the same video frame can differ by this much after rounding.
TOUCHING_SECONDS: Seconds = 0.002


class WordOff(State):
    word: str
    reference: Seconds
    draft: Seconds
    off: Seconds


class WordCheck(State):
    matched: int
    off: list[WordOff]
    left_out: list[str]
    added: list[str]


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


class ShownWord(NamedTuple):
    word: str
    at: Seconds
    y: float
    x: float


def check_reference(
    folder: Folder, cut: Revision, fps: float, length: Seconds
) -> ReferenceCheck | None:
    name = brief(folder).reference
    if not name:
        return None
    try:
        path, video = reference_path(folder, name)
    except UserError:
        return None
    settings = folder_settings(folder)
    parts = Parts(folder, path)
    song = parts.song(folder, cut.settings.song.reel_start)
    texts = parts.text(video, settings.reference.text_every) if song else None
    shots = parts.shots(video, settings.reference)
    words = None
    if texts is not None:
        words = compare_words(
            reference_words(with_reel_times(texts, song), length),
            draft_words(cut, length),
            settings.checks.reference_words,
        )
    draft_shots = _draft_shots(cut, fps)
    later = song.reel if song else 0
    return ReferenceCheck(
        name=name,
        same_song=song is not None,
        words=words,
        pace=pace_side_by_side(
            [ShotSpan(s.start + later, s.end + later, s.length) for s in shots],
            draft_shots,
            length,
            settings.reference.pace_seconds,
        ),
        transitions=Transitions(
            reference=_kinds_of_the_reference(shots),
            draft=dict(Counter(kind_of(clip.then) for clip in cut.clips[:-1])),
        ),
    )


def reference_words(texts: Sequence[OnScreenText], length: Seconds) -> list[ShownWord]:
    found = []
    spans = sorted(
        (each for each in texts if each.text != HIDDEN_PLACE),
        key=lambda each: (each.start, each.y, each.x),
    )
    for span in spans:
        for word in _new_words(span, spans):
            if span.reel is not None and span.reel < length:
                found.append(ShownWord(word, span.reel, span.y, span.x))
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


def draft_words(cut: Revision, length: Seconds) -> list[ShownWord]:
    found = [
        ShownWord(word, round(start + after, 3), y, x)
        for start, settings in _texts_of_the_draft(cut)
        for x, y in [(_first(settings["x"]), _first(settings["y"]))]
        for word, after in words_and_arrivals(settings)
    ]
    return sorted(
        (each for each in found if each.at < length),
        key=lambda each: (each.at, each.y, each.x),
    )


def _texts_of_the_draft(cut: Revision) -> Iterator[tuple[Seconds, dict[str, Any]]]:
    text = effects.find("text").settings
    for use in cut.effects:
        if use.effect == "text":
            yield use.from_, dict(text.model_validate(use.settings))
    for inset in cut.insets:
        if inset.matte and inset.matte.matte == "text":
            words = inset.matte.settings["words"]
            yield (
                inset.from_,
                {
                    "words": words,
                    "piece": "all",
                    "number": None,
                    "order": "forward",
                    "seed": 0,
                    "times": None,
                    "gap": 0,
                    "delay": 0,
                    "x": inset.matte.settings.get("x", 0.5),
                    "y": inset.matte.settings.get("y", 0.5),
                },
            )


def _first(position: float | list[Key]) -> float:
    return position[0].value if isinstance(position, list) else position


def compare_words(
    theirs: Sequence[ShownWord], ours: Sequence[ShownWord], allowed: Seconds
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
    off = [
        WordOff(
            word=their.word,
            reference=their.at,
            draft=our.at,
            off=round(our.at - their.at, 3),
        )
        for their, our in matched
    ]
    paired_theirs = {a + n for a, _, size in pairs for n in range(size)}
    paired_ours = {b + n for _, b, size in pairs for n in range(size)}
    return WordCheck(
        matched=len(matched),
        off=[each for each in off if abs(each.off) > allowed],
        left_out=[w.word for n, w in enumerate(theirs) if n not in paired_theirs],
        added=[w.word for n, w in enumerate(ours) if n not in paired_ours],
    )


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
