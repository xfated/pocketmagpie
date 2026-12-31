import json
from collections.abc import Iterator
from itertools import pairwise
from typing import Annotated, Any, NamedTuple

from pydantic import Field, TypeAdapter, ValidationError

from pocketmagpie import edit, effects, health, transitions
from pocketmagpie.analyse import footage_length, load_shots
from pocketmagpie.assemble import (
    BY_HAND_COMMAND,
    BY_HAND_REASON,
    Clip,
    Head,
    Revision,
    assemble_step,
    footage_span,
    heard_footage,
    load_revision,
    parts_shown,
    reel_starts,
)
from pocketmagpie.comments import Replaced, close_replaced, replaced_by_hand
from pocketmagpie.edit_changes import changed
from pocketmagpie.effects import magpie
from pocketmagpie.effects.text import NUMBER_MARK, pieces_have_time, pieces_of
from pocketmagpie.machines import render_holder
from pocketmagpie.picks import follow_swaps
from pocketmagpie.presets import presets
from pocketmagpie.project import ProjectSettings, project_settings
from pocketmagpie.proxies import clips
from pocketmagpie.render import Rendered, render, render_step, rendered
from pocketmagpie.scan import File
from pocketmagpie.state import (
    ROUNDED_TIME_SECONDS,
    Folder,
    Seconds,
    State,
    UserError,
    folder_settings,
    frame_at,
    locked,
    refuse_claude,
)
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
KEPT_BY_A_PHOTO = ("until", "then", "moves")
KEPT_BY_ANOTHER_CLIP = (*KEPT_BY_A_PHOTO, "sound")
IN_PIECES = ("piece", "gap", "times", "one_at_a_time", "order")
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
    settings = move.get("settings", {})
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


CHANGES: TypeAdapter[list[Change]] = TypeAdapter(
    Annotated[list[Change], Field(min_length=1)]
)


def parsed_changes(text: str) -> list[Change]:
    try:
        return CHANGES.validate_json(text)
    except ValidationError:
        raise UserError(
            "That isn't a list of changes by hand. Fix: give a list such as "
            '[{"part": "clips/3", "clip": "c014", "at": 12.5}, '
            '{"part": "effects/2", "words": "DAY ONE"}]'
        ) from None


def make_by_hand(folder: Folder, head: Head | None, changes: list[Change]) -> Rendered:
    refuse_claude("Only the user changes things by hand. Fix: pmag build --changes")
    health.wait_for_room("rendering", folder_settings(folder).health)
    step = render_step(folder, final=False)
    holder = render_holder(step.name)
    # A final render takes these two locks in the same order, so neither waits for the other.
    with (
        locked(assemble_step(folder).lock, holder=holder),
        locked(step.lock, holder=holder),
    ):
        before = load_revision(folder)
        if head and (head.alternative, head.revision) != (
            before.alternative,
            before.revision,
        ):
            raise UserError(
                "The video changed since you opened this draft. Fix: open the newest "
                "draft and try again"
            )
        settings = project_settings(folder)
        listed = json.dumps(_as_build_changes(folder, before, changes))
        whole = json.dumps(changed(edit.show(folder), listed))
        edit.build(folder, whole, dry_run=False, command=BY_HAND_COMMAND)
        after = load_revision(folder)
        try:
            made = render(folder, final=False)
        except BaseException:
            _go_back(folder, before, after, settings)
            raise
        problems = _follow_up(folder, before, after)
        return made.model_copy(update={"warnings": made.warnings + problems})


def _go_back(
    folder: Folder, before: Revision, after: Revision, settings: ProjectSettings
) -> None:
    if after.revision == before.revision:
        return
    edit.restore(folder, before.revision, before.alternative)
    settings.save(folder.artifacts / "project.json")
    for path, video in rendered(folder, None).items():
        made_from = (video.alternative, video.revision)
        if not video.final and made_from == (after.alternative, after.revision):
            path.unlink(missing_ok=True)


def _follow_up(folder: Folder, before: Revision, after: Revision) -> list[str]:
    replaced = replaced_by_hand(before, after)
    try:
        _move_ticks(folder, after, replaced)
        close_replaced(folder, replaced)
    except (UserError, OSError, ValidationError) as error:
        said = "The draft is ready, but your ticks and notes couldn't follow it"
        return [f"{said}: {error}"]
    return []


def _move_ticks(folder: Folder, after: Revision, replaced: Replaced) -> None:
    chosen = [after.clips[number - 1] for number in replaced.clips]
    if chosen:
        follow_swaps(
            folder,
            parts_shown(list(replaced.clips.values()), [], []),
            parts_shown(chosen, [], []),
        )


def _as_build_changes(
    folder: Folder, cut: Revision, changes: list[Change]
) -> list[Facts]:
    listed, plan = changeable(folder), edit.show(folder)
    shots = {each.part: each for each in listed.shots}
    words = {part: each for each in listed.words for part in each.parts}
    made: list[Facts] = []
    done: set[str] = set()
    for change in changes:
        is_swap = isinstance(change, Swap)
        row = shots.get(change.part) if is_swap else words.get(change.part)
        if row is None:
            kind = "shot" if is_swap else "text"
            raise UserError(
                f"There is no {kind} {change.part} in this draft. Fix: pmag by-hand"
            )
        if row.part in done:
            raise UserError(f"{row.part} is given twice. Fix: change it once")
        done.add(row.part)
        if row.reason:
            raise UserError(
                f"{change.part} can't be changed by hand, because {row.reason}. "
                "Fix: ask Claude for it in a note"
            )
        if isinstance(change, Swap):
            number = _number_in(row.part)
            old = plan["clips"][number - 1]
            new = _swapped(folder, old, cut.clips[number - 1], change)
            made.append({"set": row.part, "to": new})
        else:
            assert isinstance(row, WordsByHand)
            made += _reworded(folder, cut, plan, row.parts, change.words)
    return made


def _number_in(part: str) -> int:
    return int(part.rpartition("/")[2])


def _swapped(folder: Folder, printed: Facts, old: Clip, wanted: Swap) -> Facts:
    file = next((each for each in clips(folder) if each.clip == wanted.clip), None)
    if file is None:
        raise UserError(f"There is no clip {wanted.clip}. Fix: choose another clip")
    if wanted.clip == printed["clip"]:
        kept = printed | {"crops": _without_places(printed.get("crops", {}))}
        first_heard, last_heard = heard_footage(old)
        lead, footage = old.in_ - first_heard, last_heard - old.in_
    else:
        names = KEPT_BY_A_PHOTO if file.kind == "photo" else KEPT_BY_ANOTHER_CLIP
        kept = {name: printed[name] for name in names if name in printed}
        lead, footage = 0, old.length
    return kept | {
        "clip": wanted.clip,
        "in": 0.0
        if file.kind == "photo"
        else _start(folder, file, wanted.at, lead, footage),
        "why": BY_HAND_REASON,
        "by_hand": True,
    }


def _without_places(crops: Facts) -> Facts:
    kept = {
        shape: {name: crop[name] for name in ("mode", "behind") if name in crop}
        for shape, crop in crops.items()
    }
    return {shape: crop for shape, crop in kept.items() if crop}


def _start(
    folder: Folder, file: File, wanted: Seconds, lead: Seconds, footage: Seconds
) -> Seconds:
    latest = footage_length(load_shots(folder).lengths, file) - footage
    if latest < lead - ROUNDED_TIME_SECONDS:
        raise UserError(
            f"{file.clip} is too short for this shot, which needs "
            f"{lead + footage:.2f} s of it. Fix: choose another clip"
        )
    return round(max(lead, min(wanted, latest)), 6)


def _reworded(
    folder: Folder, cut: Revision, plan: Facts, parts: list[str], words: str
) -> list[Facts]:
    if pieces_of(words, "letter") == 0:
        return [{"remove": part} for part in parts]
    in_seconds = edit.show(folder, as_seconds=True, cut=cut)["effects"]
    found = presets(folder)
    shapes = cut.settings.formats or found.defaults.formats
    rates = {found.formats[shape].fps for shape in shapes}
    made = []
    for part in parts:
        number = _number_in(part) - 1
        effect = plan["effects"][number]
        settings = effect["settings"] | {"words": words}
        if not _come_in_time(in_seconds[number], words, rates):
            settings = {k: v for k, v in settings.items() if k not in IN_PIECES}
        new = effect | {"settings": settings, "by_hand": True}
        made.append({"set": part, "to": new})
    return made


def _come_in_time(effect: Facts, words: str, rates: set[float]) -> bool:
    start, end = _span(effect)
    try:
        settings = effects.check("text", effect["settings"] | {"words": words})
    except (UserError, ValueError):
        return False
    return all(
        pieces_have_time(settings, fps, frame_at(end, fps) - frame_at(start, fps))
        for fps in rates
    )
