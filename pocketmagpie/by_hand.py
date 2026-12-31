import json
from collections.abc import Iterator
from contextlib import suppress
from itertools import pairwise
from pathlib import Path
from typing import Annotated, Any, NamedTuple

from pydantic import Field, TypeAdapter, ValidationError

from pocketmagpie import edit, effects, health, transitions
from pocketmagpie.analyse import is_analysed, load_shots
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
    move_head,
    parts_shown,
    reel_starts,
)
from pocketmagpie.collage import ends
from pocketmagpie.comments import (
    Replaced,
    close_replaced,
    is_same_edit,
    replaced_by_hand,
)
from pocketmagpie.edit_changes import changed
from pocketmagpie.effects import magpie
from pocketmagpie.effects.text import NUMBER_MARK, pieces_have_time, pieces_of
from pocketmagpie.picks import follow_swaps
from pocketmagpie.presets import presets
from pocketmagpie.project import change_settings, project_settings
from pocketmagpie.proxies import clips, proxy_path, proxy_setup
from pocketmagpie.render import (
    Made,
    Rendered,
    edit_and_video_held,
    render,
    render_step,
    rendered,
)
from pocketmagpie.scan import File
from pocketmagpie.state import (
    ROUNDED_TIME_SECONDS,
    Busy,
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

GONE = "Its clip isn't in the folder any more."
FLOWS = "It flows into the shot next to it."
ONE_MOVEMENT = "It is one movement with the shot next to it."
COVERED = "Something was placed on top of it."
EFFECT_FOR_IT = "It has an effect made just for it."
WORKED_ON = "Its picture was specially made."
PLAYS_ANOTHER_WAY = "It stands still, runs backwards or changes speed."
SOUND_FOR_IT = "Its sound was made just for it."
COUNTS = "They count or roll."
PLACED_AROUND = "Something was placed around them."

STARTED = "by-hand-started.json"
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
    earliest: Seconds
    latest: Seconds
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
    clips: list[str]


class Swap(State):
    part: str
    clip: str
    at: Annotated[Seconds, Field(ge=0)]


class Reword(State):
    part: str
    words: str


Change = Swap | Reword
Changes = Annotated[list[Change], Field(min_length=1)]


class Started(Head):
    song_start: Seconds
    song_delay: Seconds
    length: Seconds


class _Reel(NamedTuple):
    cut: Revision
    plan: Facts
    seconds: Seconds
    frame_seconds: Seconds
    files: dict[str, File]
    ready: dict[str, Seconds]
    shows_magpie: bool

    def numbered(self, name: str) -> Iterator[tuple[str, Facts]]:
        for number, each in enumerate(self.plan.get(name, []), 1):
            yield f"{name}/{number}", each

    def flows_through_a_picture_on_top(self, clip: Clip, span: Span) -> bool:
        start, end = span
        beside = (start - self.frame_seconds, end + self.frame_seconds)
        cells = ((all, each) for all in self.cut.collages for each in all.cells)
        on_top = [
            *((each.file, (each.from_, each.to)) for each in self.cut.insets),
            *((each.file, (each.lands, ends(all, each))) for all, each in cells),
        ]
        return any(
            file == clip.file and _overlap(beside, shown) for file, shown in on_top
        )

    def is_covered(self, span: Span) -> bool:
        return any(
            _overlap(span, _span(each))
            for name in ("insets", "collages")
            for _, each in self.numbered(name)
        )


def changeable(folder: Folder) -> ByHand:
    undo_interrupted(folder)
    reel = _read(folder)
    return ByHand(
        revision=reel.cut.revision,
        alternative=reel.cut.alternative,
        shots=_shots(reel),
        words=_words(reel),
        clips=[str(reel.files[id].clip) for id in reel.ready],
    )


def _read(folder: Folder) -> _Reel:
    cut = load_revision(folder)
    files, found = clips(folder), presets(folder)
    return _Reel(
        cut,
        edit.show(folder, as_seconds=True, cut=cut),
        edit.reel_length(cut),
        1 / found.defaults.fps,
        {file.id: file for file in files},
        _lengths_of_ready_clips(folder, files),
        found.magpie.hidden_in_videos,
    )


def _lengths_of_ready_clips(folder: Folder, files: list[File]) -> dict[str, Seconds]:
    if not is_analysed(folder):
        return {}
    lengths, setup = load_shots(folder).lengths, proxy_setup(folder)
    return {
        file.id: lengths[file.id]
        for file in files
        if file.id in lengths and proxy_path(folder, file, setup).exists()
    }


def _shots(reel: _Reel) -> list[ShotByHand]:
    starts = reel_starts(reel.cut.clips)
    placed = zip(reel.plan["clips"], starts, strict=True)
    return [
        _shot(reel, number, printed, clip, start)
        for number, (printed, (clip, start)) in enumerate(placed, 1)
    ]


def _shot(
    reel: _Reel, number: int, printed: Facts, clip: Clip, start: Seconds
) -> ShotByHand:
    earliest, latest = _starts_within_its_clip(reel, clip)
    return ShotByHand.model_validate(
        {
            "part": f"clips/{number}",
            "clip": printed["clip"],
            "in": clip.in_,
            "start": round(start, 6),
            "seconds": round(clip.length, 6),
            "footage_seconds": round(clip.out - clip.in_, 6),
            "earliest": earliest,
            "latest": latest,
            "reason": _why_no_swap(reel, number, printed, start),
        }
    )


def _starts_within_its_clip(reel: _Reel, clip: Clip) -> Span:
    file = reel.files.get(clip.file)
    if file is None or clip.file not in reel.ready:
        return clip.in_, clip.in_
    return _earliest_and_latest_start(
        file, reel.ready[clip.file], *_lead_and_footage(clip)
    )


def _lead_and_footage(clip: Clip) -> tuple[Seconds, Seconds]:
    first_heard, last_heard = heard_footage(clip)
    return clip.in_ - first_heard, last_heard - clip.in_


def _earliest_and_latest_start(
    file: File, length: Seconds, lead: Seconds, footage: Seconds
) -> Span:
    if file.kind == "photo":
        return 0.0, 0.0
    return round(lead, 6), round(length - footage, 6)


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
    if reel.flows_through_a_picture_on_top(clip, span):
        return FLOWS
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


def parsed_changes(text: str) -> list[Change]:
    try:
        return TypeAdapter[list[Change]](Changes).validate_json(text)
    except ValidationError:
        raise UserError(
            "That isn't a list of changes by hand. Fix: give a list such as "
            '[{"part": "clips/3", "clip": "c014", "at": 12.5}, '
            '{"part": "effects/2", "words": "DAY ONE"}]'
        ) from None


def make_by_hand(folder: Folder, head: Head | None, changes: list[Change]) -> Rendered:
    refuse_claude("Only the user changes things by hand. Fix: pmag build --changes")
    health.wait_for_room("rendering", folder_settings(folder).health)
    with edit_and_video_held(render_step(folder, final=False)):
        undo_interrupted(folder)
        before = load_revision(folder)
        if head and not is_same_edit(head, before):
            raise UserError(
                "The video changed since you opened this draft. Fix: open the newest "
                "draft and try again"
            )
        plan = edit.show(folder)
        asked = _as_build_changes(folder, _read(folder), plan, changes)
        whole = json.dumps(changed(plan, json.dumps(asked)))
        settings = project_settings(folder)
        started = Started(
            alternative=before.alternative,
            revision=before.revision,
            song_start=settings.song.start,
            song_delay=settings.song.delay,
            length=settings.length,
        )
        started.save(folder.artifacts / STARTED)
        try:
            edit.build(folder, whole, dry_run=False, command=BY_HAND_COMMAND)
            made = render(folder, final=False)
        except BaseException:
            _go_back(folder, started)
            raise
        (folder.artifacts / STARTED).unlink()
        problems = _follow_up(folder, before, load_revision(folder))
        return made.model_copy(update={"warnings": made.warnings + problems})


def undo_interrupted(folder: Folder) -> None:
    path = folder.artifacts / STARTED
    if not path.exists():
        return
    with suppress(Busy), locked(assemble_step(folder).lock, patience=0):
        if path.exists():
            started, now = Started.load(path), load_revision(folder)
            if not is_same_edit(now, started) and _is_drawn(folder, now):
                path.unlink()
            else:
                _go_back(folder, started)


def _is_drawn(folder: Folder, cut: Revision) -> bool:
    shapes = cut.settings.formats or presets(folder).defaults.formats
    drawn = {video.format for video in _drafts_of(folder, cut).values()}
    return drawn.issuperset(shapes)


def _go_back(folder: Folder, started: Started) -> None:
    now = load_revision(folder)
    was_built = (now.command, now.alternative, now.parent) == (
        BY_HAND_COMMAND,
        started.alternative,
        started.revision,
    )
    if was_built or is_same_edit(now, started):
        song = {"start": started.song_start, "delay": started.song_delay}
        change_settings(folder, {"song": song, "length": started.length})
    if was_built:
        move_head(folder, load_revision(folder, started))
        for path in _drafts_of(folder, now):
            path.unlink(missing_ok=True)
    (folder.artifacts / STARTED).unlink()


def _drafts_of(folder: Folder, cut: Revision) -> dict[Path, Made]:
    return {
        path: video
        for path, video in rendered(folder, None).items()
        if not video.final
        and (video.alternative, video.revision) == (cut.alternative, cut.revision)
    }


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
    folder: Folder, reel: _Reel, plan: Facts, changes: list[Change]
) -> list[Facts]:
    shots = {each.part: each for each in _shots(reel)}
    words = {part: each for each in _words(reel) for part in each.parts}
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
                f"{change.part} can't be changed by hand. {row.reason} "
                "Fix: ask Claude for it in a note"
            )
        if isinstance(change, Swap):
            old = plan["clips"][_number_in(row.part) - 1]
            made.append({"set": row.part, "to": _swapped(reel, old, change)})
        else:
            assert isinstance(row, WordsByHand)
            made += _reworded(folder, reel, plan, row.parts, change.words)
    return made


def _number_in(part: str) -> int:
    return int(part.rpartition("/")[2])


def _swapped(reel: _Reel, printed: Facts, wanted: Swap) -> Facts:
    old = reel.cut.clips[_number_in(wanted.part) - 1]
    file = next(
        (each for each in reel.files.values() if each.clip == wanted.clip), None
    )
    if file is None:
        raise UserError(f"There is no clip {wanted.clip}. Fix: choose another clip")
    if file.id not in reel.ready:
        raise UserError(
            f"{Path(file.path).name} isn't ready yet, so it can't be used in the video. "
            "Fix: choose another clip, or run pmag proxies and pmag analyse"
        )
    if wanted.clip == printed["clip"]:
        kept = printed | {"crops": _without_places(printed.get("crops", {}))}
        lead, footage = _lead_and_footage(old)
    else:
        names = KEPT_BY_A_PHOTO if file.kind == "photo" else KEPT_BY_ANOTHER_CLIP
        kept = {name: printed[name] for name in names if name in printed}
        lead, footage = 0, old.length
    return kept | {
        "clip": wanted.clip,
        "in": _nearest_possible_start(
            file, reel.ready[file.id], wanted.at, lead, footage
        ),
        "why": BY_HAND_REASON,
        "by_hand": True,
    }


def _without_places(crops: Facts) -> Facts:
    kept = {
        shape: {name: crop[name] for name in ("mode", "behind") if name in crop}
        for shape, crop in crops.items()
    }
    return {shape: crop for shape, crop in kept.items() if crop}


def _nearest_possible_start(
    file: File, length: Seconds, wanted: Seconds, lead: Seconds, footage: Seconds
) -> Seconds:
    earliest, latest = _earliest_and_latest_start(file, length, lead, footage)
    if latest < earliest - ROUNDED_TIME_SECONDS:
        raise UserError(
            f"{Path(file.path).name} is too short for this shot, which needs "
            f"{lead + footage:.2f} s of it. Fix: choose another clip"
        )
    return max(earliest, min(wanted, latest))


def _reworded(
    folder: Folder, reel: _Reel, plan: Facts, parts: list[str], words: str
) -> list[Facts]:
    if pieces_of(words, "letter") == 0:
        return [{"remove": part} for part in parts]
    found = presets(folder)
    shapes = reel.cut.settings.formats or found.defaults.formats
    rates = {found.formats[shape].fps for shape in shapes}
    made = []
    for part in parts:
        number = _number_in(part) - 1
        effect = plan["effects"][number]
        settings = effect["settings"] | {"words": words}
        if not _come_in_time(reel.plan["effects"][number], words, rates):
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
