from collections.abc import Iterator
from itertools import pairwise
from typing import Annotated, Any, NamedTuple

from pydantic import Field

from pocketmagpie import edit, transitions
from pocketmagpie.assemble import (
    Clip,
    Head,
    Revision,
    footage_span,
    load_revision,
    reel_starts,
)
from pocketmagpie.effects import magpie
from pocketmagpie.effects.text import NUMBER_MARK
from pocketmagpie.presets import presets
from pocketmagpie.proxies import clips
from pocketmagpie.render import Rendered
from pocketmagpie.scan import File
from pocketmagpie.state import Folder, Seconds, State, UserError, refuse_claude
from pocketmagpie.steady import Held

GONE = "its clip isn't in the folder any more"
FLOWS = "it flows into the shot before or after it"
ONE_MOVEMENT = "it is one movement with the shot before or after it"
COVERED = "something was placed on top of this moment"
EFFECT_FOR_IT = "an effect was made for this moment"
WORKED_ON = "the picture was worked on just for this moment"
PLAYS_ANOTHER_WAY = "it is still, runs backwards or changes speed"
SOUND_FOR_IT = "its sound is timed to this moment"
COUNTS = "they count or roll"
PLACED_AROUND = "something was placed around them"

TIED_TO_A_PICTURE = frozenset({"matte", "clip", "moment", "object", "around"})
LARGEST_KEPT_ZOOM = 1.3
SAME_FOOTAGE_SECONDS = 0.05
TOUCHING_SECONDS = 1e-3

type Span = tuple[Seconds, Seconds]
type Facts = dict[str, Any]


class ShotByHand(State):
    part: str
    clip: str
    in_: Seconds = Field(alias="in")
    start: Seconds
    seconds: Seconds
    footage_seconds: Seconds
    reason: str | None


class WordsByHand(State):
    part: str
    words: str
    start: Seconds
    parts: list[str]
    reason: str | None


class ByHand(State):
    revision: int
    alternative: str
    shots: list[ShotByHand]
    words: list[WordsByHand]


class Swap(State):
    part: str
    clip: str
    at: Annotated[Seconds, Field(ge=0)]


class Reword(State):
    part: str
    words: str


Change = Swap | Reword


class _Reel(NamedTuple):
    cut: Revision
    plan: Facts
    seconds: Seconds
    files: dict[str, File]
    shows_magpie: bool

    def numbered(self, name: str) -> Iterator[tuple[str, Facts]]:
        for number, each in enumerate(self.plan.get(name, []), 1):
            yield f"{name}/{number}", each

    def is_covered(self, span: Span) -> bool:
        return any(
            _overlap(span, _span(each))
            for name in ("insets", "collages")
            for _, each in self.numbered(name)
        )


def changeable(folder: Folder) -> ByHand:
    reel = _read(folder)
    return ByHand(
        revision=reel.cut.revision,
        alternative=reel.cut.alternative,
        shots=_shots(reel),
        words=_words(reel),
    )


def _read(folder: Folder) -> _Reel:
    cut = load_revision(folder)
    return _Reel(
        cut,
        edit.show(folder, as_seconds=True, cut=cut),
        edit.reel_length(cut),
        {file.id: file for file in clips(folder)},
        presets(folder).magpie.hidden_in_videos,
    )


def _shots(reel: _Reel) -> list[ShotByHand]:
    return [
        ShotByHand.model_validate(
            {
                "part": f"clips/{number}",
                "clip": printed["clip"],
                "in": clip.in_,
                "start": round(start, 6),
                "seconds": round(clip.length, 6),
                "footage_seconds": round(clip.out - clip.in_, 6),
                "reason": _why_no_swap(reel, number, printed, start),
            }
        )
        for number, (printed, (clip, start)) in enumerate(
            zip(reel.plan["clips"], reel_starts(reel.cut.clips), strict=True), 1
        )
    ]


def _why_no_swap(
    reel: _Reel, number: int, printed: Facts, start: Seconds
) -> str | None:
    shots = reel.cut.clips
    clip = shots[number - 1]
    around = shots[max(number - 2, 0) : number + 1]
    span = (start, start + clip.length)
    file = reel.files.get(clip.file)
    if file is None:
        return GONE
    if any(map(_flows_on, around[:-1])) or (clip is shots[-1] and _flows_away(clip)):
        return FLOWS
    if any(_runs_on(one, following) for one, following in pairwise(around)):
        return ONE_MOVEMENT
    if reel.is_covered(span):
        return COVERED
    if _has_effect_for_it(reel, span):
        return EFFECT_FOR_IT
    if _is_worked_on(clip, printed):
        return WORKED_ON
    is_held = clip.freeze and file.kind != "photo"
    if is_held or clip.reverse or isinstance(clip.speed, list):
        return PLAYS_ANOTHER_WAY
    if any(sound.typing_of == printed["clip"] for sound in reel.cut.sounds):
        return SOUND_FOR_IT
    return None


def _flows_on(clip: Clip) -> bool:
    return clip.then.transition != transitions.CUT


def _flows_away(last: Clip) -> bool:
    return last.then.transition not in (transitions.CUT, "dip")


def _runs_on(one: Clip, following: Clip) -> bool:
    if one.file != following.file or one.by_hand or following.by_hand:
        return False
    if isinstance(one.speed, list) or isinstance(following.speed, list):
        return True
    last_seen, first_seen = _seen(one)[1], _seen(following)[0]
    return abs(last_seen - first_seen) <= SAME_FOOTAGE_SECONDS


def _seen(clip: Clip) -> Span:
    start, end = footage_span(clip)
    return (end, start) if clip.reverse else (start, end)


def _overlap(one: Span, other: Span) -> bool:
    return min(one[1], other[1]) - max(one[0], other[0]) > TOUCHING_SECONDS


def _span(printed: Facts) -> Span:
    return printed.get("from", 0.0), printed["to"]


def _has_effect_for_it(reel: _Reel, span: Span) -> bool:
    for _, effect in reel.numbered("effects"):
        if effect["effect"] == magpie.NAME and not reel.shows_magpie:
            continue
        start, end = _span(effect)
        is_general = effect["effect"] == "text" or end - start >= reel.seconds / 2
        if _overlap(span, (start, end)) and (
            not is_general or _is_tied_to_a_picture(effect)
        ):
            return True
    return False


def _is_tied_to_a_picture(effect: Facts) -> bool:
    return not TIED_TO_A_PICTURE.isdisjoint(_names_in(effect.get("settings", {})))


def _names_in(setting: Any) -> Iterator[str]:
    if isinstance(setting, dict):
        yield from setting
        setting = list(setting.values())
    if isinstance(setting, list):
        for each in setting:
            yield from _names_in(each)


def _is_worked_on(clip: Clip, printed: Facts) -> bool:
    return (
        bool(clip.zones or clip.making_of)
        or isinstance(clip.steady, Held)
        or isinstance(clip.soft, list)
        or not all(map(_is_small_zoom, printed.get("moves", [])))
    )


def _is_small_zoom(move: Facts) -> bool:
    settings = move["settings"]
    if move["move"] != "frame" or not settings.keys() <= {"zoom"}:
        return False
    zoom = settings.get("zoom", 1)
    values = [key["value"] for key in zoom] if isinstance(zoom, list) else [zoom]
    return all(1 <= value <= LARGEST_KEPT_ZOOM for value in values)


def _words(reel: _Reel) -> list[WordsByHand]:
    same: dict[str, list[tuple[str, Facts]]] = {}
    for part, effect in reel.numbered("effects"):
        if effect["effect"] == "text":
            same.setdefault(effect["settings"]["words"], []).append((part, effect))
    return [
        WordsByHand(
            part=shown[0][0],
            words=words,
            start=_span(shown[0][1])[0],
            parts=[part for part, _ in shown],
            reason=_why_no_other_words(reel, [effect for _, effect in shown]),
        )
        for words, shown in same.items()
    ]


def _why_no_other_words(reel: _Reel, shown: list[Facts]) -> str | None:
    if any(
        NUMBER_MARK in each["settings"]["words"] or "roll" in each["settings"]
        for each in shown
    ):
        return COUNTS
    if any(
        _is_tied_to_a_picture(each) or reel.is_covered(_span(each)) for each in shown
    ):
        return PLACED_AROUND
    return None


def make_by_hand(folder: Folder, head: Head | None, changes: list[Change]) -> Rendered:
    refuse_claude("Only the user changes things by hand. Fix: pmag build --changes")
    raise UserError("Changes by hand can't be made yet")
