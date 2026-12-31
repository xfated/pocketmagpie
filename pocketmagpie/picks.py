import operator
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from typing import Annotated, Any, Literal, NamedTuple

from pydantic import BeforeValidator, Field, PlainSerializer

from pocketmagpie.assemble import Part, last_revision, used_parts
from pocketmagpie.moments import UnusedMoment, moment_actions
from pocketmagpie.notes import checked_text, clip_file
from pocketmagpie.project import change_settings, project_settings
from pocketmagpie.proxies import ProxySetup, clips, left_out_files, proxy_setup
from pocketmagpie.scan import File, library
from pocketmagpie.scenes import saved_scenes
from pocketmagpie.state import (
    OWNER_ACTORS,
    Folder,
    Reading,
    State,
    UserError,
    actor,
    and_joined,
    locked,
    refuse_claude,
    said_by,
    strictly,
)

WHY_LENGTH = 200
ROUNDING_SECONDS = 0.001
WHOLE_SLACK_SECONDS = 0.1

Was = Literal["ticked", "unticked", "unset"]
WAS_TICKED: dict[Was, bool | None] = {"ticked": True, "unticked": False, "unset": None}
Change = Literal["added", "taken_out"]


def _read_stretches(saved: Any) -> Any:
    if saved is None:
        return []
    one = isinstance(saved, list) and saved and not isinstance(saved[0], list | tuple)
    return [saved] if one else saved


def _written_stretches(stretches: list[Part]) -> Part | list[Part] | None:
    if len(stretches) > 1:
        return stretches
    return stretches[0] if stretches else None


Stretches = Annotated[
    list[Part],
    BeforeValidator(_read_stretches),
    PlainSerializer(_written_stretches),
]


class Pick(State):
    ticked: bool | None = None
    good: bool | None = None
    part: Stretches = Field(default_factory=list)
    good_parts: list[Part] = Field(default_factory=list, exclude_if=operator.not_)
    dont_use: list[Part] = Field(default_factory=list, exclude_if=operator.not_)
    taken_out: list[Part] = Field(default_factory=list, exclude_if=operator.not_)
    why: str | None = None
    actor: str | None = None
    before: Was | None = None
    before_actor: str | None = None
    before_part: Stretches = Field(default_factory=list)
    before_part_by_claude: bool = False
    before_ticked: bool = False
    before_left_out: bool = False
    before_dont_use: list[Part] = Field(default_factory=list, exclude_if=operator.not_)
    before_taken_out: list[Part] = Field(default_factory=list, exclude_if=operator.not_)
    part_by_claude: bool = False

    def forget_before(self) -> None:
        self.before = self.before_actor = None
        self.before_part = []
        self.before_dont_use, self.before_taken_out = [], []
        self.before_ticked = self.before_left_out = False
        self.before_part_by_claude = False


class Picks(State):
    picks: dict[str, Pick] = Field(default_factory=dict)


class PickRow(State):
    clip: str
    ticked: bool
    good: bool
    parts: list[Part]
    dont_use: list[Part]
    why: str | None
    by: Literal["you", "claude"] | None
    changed: Change | None
    in_cut: bool


class SceneRow(State):
    start: float
    end: float
    ticked: bool
    good: bool
    parts: list[Part]
    dont_use: bool
    changed: Change | None


class ClipRows(NamedTuple):
    pick: PickRow
    split: bool
    scenes: list[SceneRow]
    nothing_left: bool


class PickGaps(State):
    missing: list[str]
    dont_use: list[str]
    taken_out: list[str]
    unticked: list[str]

    def line(self) -> str | None:
        kinds = {
            "ticked but not used": self.missing,
            "the user doesn't want": self.dont_use,
            "taken out but used": self.taken_out,
            "used but not ticked": self.unticked,
        }
        said = [f"{kind}: {', '.join(named)}" for kind, named in kinds.items() if named]
        return f"Picks: {'; '.join(said)}." if said else None


def _path(folder: Folder) -> Path:
    return folder.artifacts / "picks.json"


def _saved(folder: Folder) -> Picks:
    return Picks.load(_path(folder)) if _path(folder).exists() else Picks()


@contextmanager
def _changed(folder: Folder) -> Iterator[dict[str, Pick]]:
    with locked(folder.artifacts / "stamps/picks.lock"):
        saved = _saved(folder)
        yield saved.picks
        saved.save(_path(folder))


def shows(one: Part, other: Part) -> bool:
    # The website's rule, _is_in_draft in the hosted job: the two change together.
    shared = min(one[1], other[1]) - max(one[0], other[0])
    return shared >= min(one[1] - one[0], other[1] - other[0]) / 2


def _is_shown(scene: Part, stretches: list[Part]) -> bool:
    return any(shows(each, scene) for each in stretches)


def _scenes_shown(scenes: list[Part], stretches: list[Part]) -> list[Part]:
    return [scene for scene in scenes if _is_shown(scene, stretches)]


def _same_tiles(scenes: list[Part], one: list[Part], other: list[Part]) -> bool:
    return bool(one) == bool(other) and _scenes_shown(scenes, one) == _scenes_shown(
        scenes, other
    )


def _holds(stretch: Part, part: Part, slack: float = ROUNDING_SECONDS) -> bool:
    start, end = stretch
    return start - slack <= part[0] and part[1] <= end + slack


def _same_stretches(one: list[Part], other: list[Part]) -> bool:
    return len(one) == len(other) and all(
        _holds(x, y) and _holds(y, x) for x, y in zip(one, other)
    )


def _cut_out(stretches: list[Part], gone: Sequence[Part]) -> list[Part]:
    for start, end in gone:
        stretches = [
            (first, last)
            for one, other in stretches
            for first, last in ((one, min(other, start)), (max(one, end), other))
            if last - first > ROUNDING_SECONDS
        ]
    return stretches


def _without(
    scenes: list[Part], stretches: list[Part], gone: Sequence[Part]
) -> list[Part]:
    shown_before = _scenes_shown(scenes, stretches)
    kept = _cut_out(stretches, gone)
    return [each for each in kept if _is_shown(each, shown_before)]


class _Clips:
    def __init__(self, folder: Folder, read: Reading = strictly) -> None:
        cut = last_revision(folder)
        self.folder, self.read = folder, read
        self.cut = used_parts(cut) if cut else None
        self.left_out = left_out_files(folder)
        self.moments: dict[str, list[Part]] = {}
        for moment in read(lambda: moment_actions(folder), []):
            self.moments.setdefault(moment.file, []).append((moment.start, moment.end))
        self._scenes: dict[str, list[Part] | None] = {}

    @cached_property
    def setup(self) -> ProxySetup:
        return proxy_setup(self.folder)

    def found(self, file: File) -> list[Part] | None:
        assert file.video
        length = file.video.duration
        if file.id not in self._scenes:
            saved = self.read(lambda: saved_scenes(self.folder, file, self.setup), None)
            bounds = [
                (round(each.start, 3), min(round(each.end, 3), length))
                for each in saved or []
            ]
            self._scenes[file.id] = bounds or None
        return self._scenes[file.id]

    def scenes(self, file: File) -> list[Part]:
        return self.found(file) or [self.whole(file)]

    def whole(self, file: File) -> Part:
        assert file.video
        return (0.0, file.video.duration)

    def tidy(self, file: File, stretches: list[Part]) -> list[Part]:
        kept: list[Part] = []
        for each in sorted(stretches, key=lambda x: (x[0], -x[1])):
            if not any(_holds(other, each) for other in kept):
                kept.append(each)
        every_scene = (0.0, self.scenes(file)[-1][1])
        if len(kept) == 1 and _holds(kept[0], every_scene, WHOLE_SLACK_SECONDS):
            return [self.whole(file)]
        return kept

    def saved_parts(self, file: File, stretches: list[Part]) -> list[Part]:
        tidy = self.tidy(file, stretches)
        return [] if tidy == [self.whole(file)] else tidy

    def good(self, file: File, pick: Pick) -> list[Part]:
        if pick.good is False:
            return []
        if pick.good:
            return pick.good_parts or [self.whole(file)]
        return _scenes_shown(self.scenes(file), self.moments.get(file.id, []))

    def default(self, file: File, pick: Pick) -> list[Part]:
        if self.cut is None:
            return _scenes_shown(self.scenes(file), self.good(file, pick))
        return _scenes_shown(self.scenes(file), self.cut.get(file.id, []))

    def ticked(self, file: File, pick: Pick) -> list[Part]:
        if pick.ticked is None:
            return self.default(file, pick)
        return (pick.part or [self.whole(file)]) if pick.ticked else []

    def picked(self, file: File, pick: Pick) -> list[Part]:
        return [] if file.id in self.left_out else self.ticked(file, pick)

    def usable(
        self, file: File, pick: Pick, stretches: list[Part], also: Sequence[Part] = ()
    ) -> list[Part]:
        if not (unwanted := [*pick.dont_use, *also]):
            return stretches
        return _without(self.scenes(file), stretches, unwanted)

    def in_video(self, file: File, pick: Pick) -> list[Part]:
        return self.usable(file, pick, self.picked(file, pick))

    def shown_by_cut(self, file: File, scenes: list[Part]) -> list[Part]:
        return _scenes_shown(scenes, (self.cut or {}).get(file.id, []))

    def before(self, file: File, pick: Pick) -> list[Part]:
        if not pick.before_ticked:
            return []
        if pick.before_part:
            return pick.before_part
        if pick.before == "unset" and (default := self.default(file, pick)):
            return default
        return [self.whole(file)]

    def usable_before(self, file: File, pick: Pick) -> list[Part]:
        return self.usable(file, pick, self.before(file, pick), pick.before_dont_use)


def _owner_unticked_all(pick: Pick) -> bool:
    return pick.ticked is False and pick.actor in OWNER_ACTORS


def _taken_out(known: _Clips, file: File, pick: Pick) -> list[Part]:
    shown = known.shown_by_cut(file, known.scenes(file))
    if pick.ticked is False:
        return shown
    ticked = known.ticked(file, pick)
    return [
        scene
        for scene in _scenes_shown(shown, pick.taken_out)
        if not _is_shown(scene, ticked)
    ]


def _by(pick: Pick) -> Literal["you", "claude"] | None:
    return None if pick.ticked is None else said_by(pick.actor)


def _clip_change(known: _Clips, file: File, pick: Pick) -> Change | None:
    if pick.before is None:
        return None
    scenes = known.scenes(file)
    before, now = (
        set(_scenes_shown(scenes, stretches))
        for stretches in (
            known.usable_before(file, pick),
            known.usable(file, pick, known.ticked(file, pick)),
        )
    )
    if pick.dont_use and not before | now:
        return None
    if not pick.ticked:
        return "taken_out"
    return "taken_out" if before - now and not now - before else "added"


def _shown_in(parts: list[Part], scene: Part) -> list[Part]:
    cut_to_it = [
        (max(start, scene[0]), min(end, scene[1]))
        for start, end in parts
        if shows((start, end), scene)
    ]
    whole = any(_holds(each, scene, WHOLE_SLACK_SECONDS) for each in cut_to_it)
    return [] if whole else cut_to_it


def _scene_rows(known: _Clips, file: File, pick: Pick) -> list[SceneRow]:
    in_video, good = known.in_video(file, pick), known.good(file, pick)
    before = known.usable_before(file, pick)
    rows = []
    for scene in known.scenes(file):
        ticked = _is_shown(scene, in_video)
        changed: Change | None = None
        if pick.before is not None and ticked != _is_shown(scene, before):
            changed = "added" if ticked else "taken_out"
        rows.append(
            SceneRow(
                start=scene[0],
                end=scene[1],
                ticked=ticked,
                good=_is_shown(scene, good),
                parts=_shown_in(pick.part, scene) if ticked and pick.ticked else [],
                dont_use=not ticked and _is_shown(scene, pick.dont_use),
                changed=changed,
            )
        )
    return rows


def clip_rows(folder: Folder, read: Reading = strictly) -> dict[str, ClipRows]:
    saved = read(lambda: _saved(folder).picks, {})
    known = _Clips(folder, read)
    rows = {}
    for file in clips(folder):
        assert file.clip
        pick = saved.get(file.id, Pick())
        row = PickRow(
            clip=file.clip,
            ticked=bool(known.in_video(file, pick)),
            good=bool(known.good(file, pick)),
            parts=pick.part,
            dont_use=pick.dont_use,
            why=pick.why,
            by=_by(pick),
            changed=_clip_change(known, file, pick),
            in_cut=file.id in (known.cut or {}),
        )
        split = file.kind == "photo" or known.found(file) is not None
        scene_rows = _scene_rows(known, file, pick)
        out = _taken_out(known, file, pick)
        nothing_left = all(
            each.dont_use or (each.start, each.end) in out for each in scene_rows
        )
        rows[file.id] = ClipRows(row, split, scene_rows, nothing_left)
    return rows


def pick_rows(folder: Folder, read: Reading = strictly) -> dict[str, PickRow]:
    return {id: rows.pick for id, rows in clip_rows(folder, read).items()}


def _waiting(picks: dict[str, Pick]) -> list[str]:
    return [id for id, pick in picks.items() if pick.before is not None]


def _named(file: File, part: Part) -> str:
    return f"{file.clip} {part[0]:g}-{part[1]:g} s"


def _unused(
    known: _Clips, file: File, parts: list[Part], shots: list[Part]
) -> list[Part]:
    unshown = [part for part in parts if not _is_shown(part, shots)]
    if len(unshown) == len(parts):
        return unshown
    scenes = known.scenes(file)
    return [part for part in unshown if len(_scenes_shown(scenes, [part])) < 2]


def pick_gaps(folder: Folder, used: dict[str, list[Part]]) -> PickGaps:
    saved, known = _saved(folder).picks, _Clips(folder)
    gaps = PickGaps(missing=[], dont_use=[], taken_out=[], unticked=[])
    for file in clips(folder):
        if not (pick := saved.get(file.id)):
            continue
        shots, clip = used.get(file.id, []), str(file.clip)
        unwanted = [shot for shot in shots if _is_shown(shot, pick.dont_use)]
        gaps.dont_use += dict.fromkeys(
            clip if file.kind == "photo" else _named(file, shot) for shot in unwanted
        )
        shots = [shot for shot in shots if shot not in unwanted]
        if pick.ticked and file.id not in known.left_out:
            parts = known.usable(file, pick, pick.part)
            left_to_use = known.usable(file, pick, [known.whole(file)])
            if not pick.part and not shots and left_to_use:
                gaps.missing.append(clip)
            gaps.missing += [
                _named(file, part) for part in _unused(known, file, parts, shots)
            ]
        taken_out = _taken_out(known, file, pick)
        for shot in shots:
            name = _named(file, shot) if pick.ticked else clip
            if _is_shown(shot, taken_out):
                found = gaps.taken_out
            elif pick.ticked is False or (
                pick.ticked and pick.part and not _is_shown(shot, pick.part)
            ):
                found = gaps.unticked
            else:
                continue
            if name not in found:
                found.append(name)
    return gaps


def _files(folder: Folder, names: list[str]) -> list[File]:
    known = {file.clip: file for file in clips(folder)}
    for name in names:
        if name not in known:
            clip_file(folder, name)
            raise UserError(f"{name} is missing from the folder. Fix: pmag scan")
    return [known[name] for name in dict.fromkeys(names)]


def _checked_part(file: File, part: Part) -> Part:
    assert file.video
    duration = file.video.duration
    start, end = round(part[0], 3), round(part[1], 3)
    if duration < end <= duration + ROUNDING_SECONDS:
        end = duration
    if not 0 <= start < end <= duration:
        raise UserError(
            f"A part is between 0 and {duration:.2f} s, and starts before "
            "it ends. Fix: change --part"
        )
    return start, end


def _refuse_the_owners_ticks(saved: dict[str, Pick], files: list[File]) -> None:
    clashes = [
        str(file.clip)
        for file in files
        if (pick := saved.get(file.id)) and pick.actor in OWNER_ACTORS and pick.ticked
    ]
    if clashes:
        raise UserError(
            f"The user ticked {and_joined(clashes)}, so nothing changed. Fix: leave "
            "that as it is, or add --asked only if the user asked for it in words"
        )


def _refuse_unwanted(
    known: _Clips, saved: dict[str, Pick], named: list[tuple[File, list[Part]]]
) -> None:
    clashes = [
        str(file.clip) if stretch == known.whole(file) else _named(file, stretch)
        for file, stretches in named
        if (pick := saved.get(file.id))
        for stretch in stretches
        if not known.usable(file, pick, [stretch])
    ]
    if clashes:
        raise UserError(
            f"The user doesn't want {and_joined(clashes)} in this video, so nothing "
            "changed. Fix: use another scene, or add --asked only if the user asked "
            "for it in words"
        )


def _adds_what_the_owner_took_out(
    known: _Clips, file: File, pick: Pick, target: list[Part]
) -> bool:
    scenes = known.scenes(file)
    now, then = (
        _scenes_shown(scenes, known.usable(file, pick, stretches))
        for stretches in (known.picked(file, pick), target)
    )
    return any(
        _is_shown(scene, pick.taken_out) or _owner_unticked_all(pick)
        for scene in _taken_out(known, file, pick)
        if scene in then and scene not in now
    )


def _refuse_what_the_owner_took_out(
    known: _Clips, saved: dict[str, Pick], targets: list[tuple[File, list[Part]]]
) -> None:
    clashes = [
        str(file.clip)
        for file, target in targets
        if (pick := saved.get(file.id))
        and _adds_what_the_owner_took_out(known, file, pick, target)
    ]
    if clashes:
        raise UserError(
            f"The user took out {and_joined(clashes)}, so nothing changed. Fix: leave "
            "it out, or add --asked only if the user asked for it in words"
        )


def _holds_the_owners_tick(pick: Pick) -> bool:
    saved_now = pick.actor in OWNER_ACTORS and pick.ticked is not None
    can_undo_to_it = pick.before_actor in OWNER_ACTORS and pick.before != "unset"
    marks = [pick.dont_use, pick.taken_out, pick.before_dont_use, pick.before_taken_out]
    return saved_now or can_undo_to_it or any(marks)


def _refuse_clearing_the_owners_ticks(
    saved: dict[str, Pick], files: list[File]
) -> None:
    clashes = [
        str(file.clip)
        for file in files
        if (pick := saved.get(file.id)) and _holds_the_owners_tick(pick)
    ]
    if clashes:
        raise UserError(
            f"The user saved the tick of {and_joined(clashes)}, so nothing changed. "
            "Fix: leave that as it is, or add --asked only if the user asked for it "
            "in words"
        )


def _owners_stretches(known: _Clips, file: File, pick: Pick) -> list[Part] | None:
    waits_on_the_owners = (
        pick.before_ticked
        and pick.before_actor in OWNER_ACTORS
        and not pick.before_part_by_claude
    )
    if waits_on_the_owners and not (pick.ticked and pick.part_by_claude):
        return known.before(file, pick)
    if pick.actor in OWNER_ACTORS and pick.ticked and not pick.part_by_claude:
        return pick.part or [known.whole(file)]
    return None


def _moves_the_owners_parts(
    known: _Clips, file: File, pick: Pick, target: list[Part]
) -> bool:
    if (owners := _owners_stretches(known, file, pick)) is None:
        return False
    theirs, wanted = known.tidy(file, owners), known.tidy(file, target)

    def is_in(stretch: Part, stretches: list[Part]) -> bool:
        return any(_same_stretches([stretch], [each]) for each in stretches)

    scenes = known.scenes(file)
    their_scenes = _scenes_shown(scenes, theirs)
    return not all(is_in(each, wanted) for each in theirs) or any(
        _scenes_shown(their_scenes, [each])
        for each in wanted
        if not is_in(each, theirs)
    )


def _refuse_the_owners_parts(
    known: _Clips, saved: dict[str, Pick], targets: list[tuple[File, list[Part]]]
) -> None:
    clashes = [
        str(file.clip)
        for file, target in targets
        if (pick := saved.get(file.id))
        and _moves_the_owners_parts(known, file, pick, target)
    ]
    if clashes:
        raise UserError(
            f"The user chose how much of {and_joined(clashes)} to use, so nothing "
            "changed. "
            "Fix: leave that as it is, or add --asked only if the user asked for it "
            "in words"
        )


def _remember_before(
    known: _Clips, file: File, pick: Pick, was: list[Part], left_out: bool
) -> None:
    names: dict[bool | None, Was] = {v: k for k, v in WAS_TICKED.items()}
    pick.before = names[pick.ticked]
    pick.before_actor, pick.before_part = pick.actor, known.saved_parts(file, was)
    pick.before_ticked, pick.before_left_out = bool(was), left_out
    pick.before_part_by_claude = pick.part_by_claude


def _put_back(known: _Clips, file: File | None, pick: Pick) -> None:
    saved = WAS_TICKED[pick.before or "unset"]
    default_moved = file is not None and not _same_tiles(
        known.scenes(file), known.before(file, pick), known.default(file, pick)
    )
    if saved is None and not pick.before_left_out and default_moved:
        pick.ticked, pick.actor = pick.before_ticked, actor()
    else:
        pick.ticked = saved
        pick.actor = None if saved is None else pick.before_actor
    pick.part = pick.before_part if pick.ticked else []
    pick.why, pick.part_by_claude = None, pick.before_part_by_claude
    pick.dont_use = list(dict.fromkeys([*pick.dont_use, *pick.before_dont_use]))
    pick.taken_out = list(dict.fromkeys([*pick.taken_out, *pick.before_taken_out]))
    pick.forget_before()


def _ticked_by_claude(
    known: _Clips,
    file: File,
    pick: Pick,
    target: list[Part],
    by_parts: bool,
    why: str | None,
    asked: bool,
    removes_marks: bool,
) -> bool:
    keeps_the_owners_parts = (
        not asked and _owners_stretches(known, file, pick) is not None
    )
    scenes, left_out = known.scenes(file), file.id in known.left_out
    leave_out = False
    goes_back = not removes_marks and _same_tiles(
        scenes, known.usable(file, pick, target), known.usable_before(file, pick)
    )
    if pick.before is not None and goes_back:
        leave_out = left_out = pick.before_left_out
        _put_back(known, file, pick)
        if not (by_parts or why):
            return leave_out
    was = [] if left_out else known.ticked(file, pick)
    changes = removes_marks or not _same_tiles(scenes, target, was)
    if pick.before is None and changes:
        _remember_before(known, file, pick, was, left_out)
    same = pick.ticked == bool(target)
    if not (same and pick.actor in OWNER_ACTORS):
        pick.actor = actor()
    pick.why = why or (pick.why if same else None)
    pick.ticked = bool(target)
    parts = known.saved_parts(file, target)
    if not _same_stretches(parts, pick.part):
        if by_parts and target and not keeps_the_owners_parts:
            pick.part_by_claude = True
        pick.part = parts
    return leave_out


def _ticked_by_owner(
    known: _Clips,
    file: File,
    pick: Pick,
    target: list[Part],
    by_parts: bool,
    why: str | None,
) -> None:
    pick.why = why or (pick.why if pick.ticked == bool(target) else None)
    says_nothing = not target and not known.default(file, pick)
    pick.ticked = None if says_nothing else bool(target)
    if by_parts:
        pick.part_by_claude = False
    pick.part = known.saved_parts(file, target)
    pick.actor = None if says_nothing else actor()
    pick.forget_before()


def _leave_out(folder: Folder, names: list[str]) -> None:
    if names:
        left_out = project_settings(folder).exclude_clips
        wanted = list(dict.fromkeys([*left_out, *names]))
        change_settings(folder, {"exclude_clips": wanted})


def _bring_back(folder: Folder, files: list[File]) -> None:
    left_out = project_settings(folder).exclude_clips
    back = {file.clip for file in files}
    if back & set(left_out):
        kept = [clip for clip in left_out if clip not in back]
        change_settings(folder, {"exclude_clips": kept})


def _save_ticks(
    folder: Folder,
    files: list[File],
    ticked: bool,
    target: Callable[[_Clips, File, Pick], list[Part]],
    named: dict[str, list[Part]],
    *,
    by_parts: bool,
    why: str | None = None,
    asked: bool = False,
) -> list[str]:
    with _changed(folder) as saved:
        claude = actor() == "claude"
        speaks_for_owner = not claude or asked
        known = _Clips(folder)
        targets = [
            (file, target(known, file, saved.get(file.id, Pick()))) for file in files
        ]
        stretches_named = [
            (file, named.get(file.id) or [known.whole(file)]) for file in files
        ]
        if claude and not asked:
            if ticked:
                _refuse_unwanted(known, saved, stretches_named)
                _refuse_what_the_owner_took_out(known, saved, targets)
            elif not by_parts:
                _refuse_the_owners_ticks(saved, files)
            if by_parts:
                _refuse_the_owners_parts(known, saved, targets)
        if ticked:
            _bring_back(folder, files)
        leave_out = []
        for (file, stretches), (_, gone) in zip(targets, stretches_named):
            pick = saved.setdefault(file.id, Pick())
            if pick.taken_out or _owner_unticked_all(pick):
                pick.taken_out = _taken_out(known, file, pick)
            scenes = known.scenes(file)
            gone_scenes = _scenes_shown(scenes, gone)
            dont_use = pick.dont_use
            if speaks_for_owner and ticked:
                pick.dont_use = _without(scenes, dont_use, gone_scenes)
            elif speaks_for_owner:
                removed = known.shown_by_cut(file, gone_scenes)
                pick.taken_out = list(dict.fromkeys([*pick.taken_out, *removed]))
            lifted, taken_out = _cut_out(dont_use, pick.dont_use), pick.taken_out
            if not claude:
                _ticked_by_owner(known, file, pick, stretches, by_parts, why)
            elif _ticked_by_claude(
                known, file, pick, stretches, by_parts, why, asked, bool(lifted)
            ):
                leave_out.append(str(file.clip))
            if pick.taken_out:
                pick.taken_out = _taken_out(known, file, pick)
            if pick.before is not None:
                pick.before_dont_use = [*pick.before_dont_use, *lifted]
                put_in = _cut_out(taken_out, pick.taken_out)
                pick.before_taken_out = [*pick.before_taken_out, *put_in]
        _leave_out(folder, leave_out)
    return [str(file.clip) for file in files]


def tick(
    folder: Folder,
    names: list[str],
    ticked: bool,
    *,
    parts: Sequence[Part] = (),
    also: bool = False,
    why: str | None = None,
    asked: bool = False,
) -> list[str]:
    files = _files(folder, names)
    if (parts or why is not None) and len(files) != 1:
        raise UserError("--part and --why are about one clip. Fix: name one clip")
    if also and not parts:
        raise UserError("--also adds a part. Fix: add --part")
    wanted = [_checked_part(files[0], part) for part in parts]
    if why is not None:
        why = checked_text(why, WHY_LENGTH, "A reason", minimum=1)

    def target(known: _Clips, file: File, pick: Pick) -> list[Part]:
        now = known.picked(file, pick)
        if wanted:
            if not ticked:
                return _without(known.scenes(file), now, wanted)
            return [*now, *wanted] if also else wanted
        if not ticked:
            return []
        if pick.ticked:
            return known.ticked(file, pick)
        if actor() == "claude" and pick.before is not None and pick.before_ticked:
            return known.before(file, pick)
        return [known.whole(file)]

    return _save_ticks(
        folder,
        files,
        ticked,
        target,
        {files[0].id: wanted} if wanted else {},
        by_parts=bool(wanted),
        why=why,
        asked=asked,
    )


def _without_replaced(
    known: _Clips, file: File, stretches: list[Part], replaced: list[Part]
) -> list[Part]:
    scenes, shots = known.scenes(file), (known.cut or {}).get(file.id, [])
    if stretches == [known.whole(file)]:
        return stretches if shots else []
    unseen = [part for part in replaced if not _is_shown(part, shots)]
    gone = [
        scene for scene in _scenes_shown(scenes, unseen) if not _is_shown(scene, shots)
    ]
    return [
        each
        for each in _without(scenes, stretches, gone)
        if not _is_shown(each, unseen)
        or _is_shown(each, shots)
        or len(_scenes_shown(scenes, [each])) > 1
    ]


def _whole_if_a_photo(file: File, part: Part) -> Part:
    assert file.video
    if file.kind == "photo":
        return (0.0, file.video.duration)
    return (part[0], min(part[1], file.video.duration))


def follow_swaps(
    folder: Folder, replaced: dict[str, list[Part]], chosen: dict[str, list[Part]]
) -> None:
    files = clips(folder)
    _untick_replaced(
        folder,
        [file for file in files if file.id in replaced and file.id not in chosen],
        replaced,
    )
    wanted = {
        file.id: [_whole_if_a_photo(file, part) for part in chosen[file.id]]
        for file in files
        if file.id in chosen
    }

    def target(known: _Clips, file: File, pick: Pick) -> list[Part]:
        now = known.picked(file, pick)
        if pick.ticked is None and known.cut:
            others = [
                shot
                for shot in known.cut.get(file.id, [])
                if not _is_shown(shot, chosen[file.id])
            ]
            now = _scenes_shown(known.scenes(file), others)
        now = _without_replaced(known, file, now, replaced.get(file.id, []))
        return [*now, *wanted[file.id]]

    chosen_files = [file for file in files if file.id in chosen]
    _save_ticks(folder, chosen_files, True, target, wanted, by_parts=True)


def _untick_replaced(
    folder: Folder, files: list[File], replaced: dict[str, list[Part]]
) -> None:
    with _changed(folder) as saved:
        known = _Clips(folder)
        for file in files:
            pick = saved.get(file.id)
            if not pick or not pick.ticked:
                continue
            now = known.ticked(file, pick)
            left = _without_replaced(known, file, now, replaced[file.id])
            if left:
                _ticked_by_owner(known, file, pick, left, by_parts=True, why=None)
            else:
                pick.ticked = pick.actor = pick.why = None
                pick.part, pick.part_by_claude = [], False
                pick.forget_before()


def tick_scenes(
    folder: Folder,
    stretches: dict[str, list[Part]],
    ticked: bool,
    part: Part | None = None,
) -> list[str]:
    files = _files(folder, list(stretches))
    if part and not (ticked and [len(each) for each in stretches.values()] == [1]):
        raise UserError("A part trims one ticked scene. Fix: send one scene")
    wanted = {
        file.id: [_checked_part(file, each) for each in stretches[str(file.clip)]]
        for file in files
    }
    trimmed = part and _checked_part(files[0], part)

    def target(known: _Clips, file: File, pick: Pick) -> list[Part]:
        now, scenes = known.picked(file, pick), wanted[file.id]
        if not ticked:
            return _without(known.scenes(file), now, scenes)
        if trimmed:
            return [*_without(known.scenes(file), now, scenes), trimmed]
        return [*now, *scenes]

    return _save_ticks(folder, files, ticked, target, wanted, by_parts=True)


def clear(folder: Folder, names: list[str], *, asked: bool = False) -> list[str]:
    files = _files(folder, names)
    with _changed(folder) as saved:
        if actor() == "claude" and not asked:
            _refuse_clearing_the_owners_ticks(saved, files)
        leave_out = []
        for file in files:
            if pick := saved.pop(file.id, None):
                if pick.before_left_out:
                    leave_out.append(str(file.clip))
                if pick.good is not None:
                    saved[file.id] = Pick(good=pick.good, good_parts=pick.good_parts)
        _leave_out(folder, leave_out)
    return [str(file.clip) for file in files]


def mark_good(
    folder: Folder, names: list[str], good: bool, parts: Sequence[Part] = ()
) -> list[str]:
    files = _files(folder, names)
    if parts and len(files) != 1:
        raise UserError("--part is about one clip. Fix: name one clip")
    wanted = [_checked_part(files[0], part) for part in parts]
    with _changed(folder) as saved:
        known = _Clips(folder)
        for file in files:
            pick = saved.setdefault(file.id, Pick())
            if not wanted:
                pick.good, pick.good_parts = good, []
                continue
            now = known.good(file, pick)
            stretches = (
                [*now, *wanted] if good else _without(known.scenes(file), now, wanted)
            )
            pick.good = bool(stretches)
            pick.good_parts = known.saved_parts(file, stretches)
    return [str(file.clip) for file in files]


def mark_dont_use(
    folder: Folder,
    names: list[str],
    dont_use: bool,
    parts: Sequence[Part] = (),
    asked: bool = False,
) -> list[str]:
    files = _files(folder, names)
    if parts and len(files) != 1:
        raise UserError("--part is about one clip. Fix: name one clip")
    wanted = [_checked_part(files[0], part) for part in parts]
    if actor() == "claude" and not asked:
        raise UserError(
            "Only the user says what they don't want in this video, so nothing "
            "changed. Fix: leave it, or add --asked only if the user asked for it "
            "in words"
        )
    with _changed(folder) as saved:
        known = _Clips(folder)
        for file in files:
            pick = saved.setdefault(file.id, Pick())
            stretches = wanted or [known.whole(file)]
            if dont_use:
                pick.dont_use = known.tidy(file, [*pick.dont_use, *stretches])
            else:
                scenes = known.scenes(file)
                gone = _scenes_shown(scenes, stretches)
                pick.dont_use = _without(scenes, pick.dont_use, gone)
                pick.before_dont_use = _without(scenes, pick.before_dont_use, gone)
    return [str(file.clip) for file in files]


def wanted_moments(folder: Folder, moments: list[UnusedMoment]) -> list[UnusedMoment]:
    saved = _saved(folder).picks
    unwanted = {
        file.clip: saved[file.id].dont_use for file in clips(folder) if file.id in saved
    }
    return [
        each
        for each in moments
        if not _is_shown((each.start, each.end), unwanted.get(each.clip, []))
    ]


def _names_of(folder: Folder, ids: list[str]) -> list[str]:
    names = {file.id: str(file.clip) for file in clips(folder)}
    return sorted(names[id] for id in ids if id in names)


def undo_changes(folder: Folder) -> list[str]:
    with _changed(folder) as saved:
        waiting = _waiting(saved)
        known = _Clips(folder)
        files = {file.id: file for file in library(folder).files if file.video}
        left_out = [id for id in waiting if saved[id].before_left_out]
        for id in waiting:
            _put_back(known, files.get(id), saved[id])
            if (file := files.get(id)) and saved[id].taken_out:
                saved[id].taken_out = _taken_out(known, file, saved[id])
        _leave_out(folder, _names_of(folder, left_out))
    return _names_of(folder, waiting)


def see_changes(folder: Folder) -> list[str]:
    refuse_claude("Only the user marks your changes as seen. Fix: leave them.")
    with _changed(folder) as saved:
        waiting = _waiting(saved)
        for id in waiting:
            saved[id].forget_before()
    return _names_of(folder, waiting)
