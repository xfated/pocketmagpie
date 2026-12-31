from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import Field

from pocketmagpie.assemble import Part, last_revision, used_parts
from pocketmagpie.moments import moment_actions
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


class Pick(State):
    ticked: bool | None = None
    good: bool | None = None
    part: Part | None = None
    more_parts: list[Part] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )
    good_parts: list[Part] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )
    why: str | None = None
    actor: str | None = None
    before: Was | None = None
    before_actor: str | None = None
    before_part: Part | None = None
    before_more_parts: list[Part] = Field(
        default_factory=list, exclude_if=lambda all_: not all_
    )
    before_part_by_claude: bool = False
    before_ticked: bool = False
    before_left_out: bool = False
    part_by_claude: bool = False

    @property
    def parts(self) -> list[Part]:
        return [self.part, *self.more_parts] if self.part else []

    @parts.setter
    def parts(self, parts: list[Part]) -> None:
        self.part, self.more_parts = parts[0] if parts else None, parts[1:]

    @property
    def before_parts(self) -> list[Part]:
        first = self.before_part
        return [first, *self.before_more_parts] if first else []

    @before_parts.setter
    def before_parts(self, parts: list[Part]) -> None:
        self.before_part = parts[0] if parts else None
        self.before_more_parts = parts[1:]

    def forget_before(self) -> None:
        self.before = self.before_actor = None
        self.before_parts = []
        self.before_ticked = self.before_left_out = False
        self.before_part_by_claude = False


class Picks(State):
    picks: dict[str, Pick] = Field(default_factory=dict)


class PickRow(State):
    clip: str
    ticked: bool
    good: bool
    parts: list[Part]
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
    changed: Change | None


class ClipRows(NamedTuple):
    pick: PickRow
    split: bool
    scenes: list[SceneRow]


class PickGaps(State):
    missing: list[str]
    taken_out: list[str]

    def line(self) -> str | None:
        said = []
        if self.missing:
            said.append(f"ticked but not used: {', '.join(self.missing)}")
        if self.taken_out:
            said.append(f"unticked but used: {', '.join(self.taken_out)}")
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


def _scenes_shown(scenes: list[Part], stretches: list[Part]) -> list[Part]:
    return [scene for scene in scenes if any(shows(each, scene) for each in stretches)]


def _same_tiles(scenes: list[Part], one: list[Part], other: list[Part]) -> bool:
    return bool(one) == bool(other) and _scenes_shown(scenes, one) == _scenes_shown(
        scenes, other
    )


def _holds(stretch: Part, part: Part) -> bool:
    start, end = stretch
    return start - ROUNDING_SECONDS <= part[0] and part[1] <= end + ROUNDING_SECONDS


def _with(stretches: list[Part], added: Sequence[Part]) -> list[Part]:
    for new in added:
        if not any(_holds(each, new) for each in stretches):
            stretches = [*(x for x in stretches if not _holds(new, x)), new]
    return sorted(stretches)


def _without(
    scenes: list[Part], stretches: list[Part], gone: Sequence[Part]
) -> list[Part]:
    shown_before = _scenes_shown(scenes, stretches)
    for start, end in gone:
        stretches = [
            (first, last)
            for one, other in stretches
            for first, last in ((one, min(other, start)), (max(one, end), other))
            if last - first > ROUNDING_SECONDS
        ]
    return [each for each in stretches if _scenes_shown(shown_before, [each])]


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
        last_end = min(self.whole(file)[1], self.scenes(file)[-1][1])
        if len(stretches) == 1:
            start, end = stretches[0]
            if start <= WHOLE_SLACK_SECONDS and end >= last_end - WHOLE_SLACK_SECONDS:
                return [self.whole(file)]
        return sorted(stretches)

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
        return (pick.parts or [self.whole(file)]) if pick.ticked else []

    def in_video(self, file: File, pick: Pick) -> list[Part]:
        return [] if file.id in self.left_out else self.ticked(file, pick)

    def before(self, file: File, pick: Pick) -> list[Part]:
        return (pick.before_parts or [self.whole(file)]) if pick.before_ticked else []


def _by(pick: Pick) -> Literal["you", "claude"] | None:
    return None if pick.ticked is None else said_by(pick.actor)


def _clip_change(known: _Clips, file: File, pick: Pick) -> Change | None:
    if pick.before is None:
        return None
    if not pick.ticked:
        return "taken_out"
    scenes = known.scenes(file)
    before = set(_scenes_shown(scenes, known.before(file, pick)))
    now = set(_scenes_shown(scenes, known.ticked(file, pick)))
    return "taken_out" if before - now and not now - before else "added"


def _shown_in(parts: list[Part], scene: Part) -> list[Part]:
    cut_to_it = [
        (max(start, scene[0]), min(end, scene[1]))
        for start, end in parts
        if shows((start, end), scene)
    ]
    whole = any(
        start <= scene[0] + WHOLE_SLACK_SECONDS
        and end >= scene[1] - WHOLE_SLACK_SECONDS
        for start, end in cut_to_it
    )
    return [] if whole else cut_to_it


def _scene_rows(known: _Clips, file: File, pick: Pick) -> list[SceneRow]:
    in_video, good = known.in_video(file, pick), known.good(file, pick)
    before = known.before(file, pick)
    rows = []
    for scene in known.scenes(file):
        ticked = bool(_scenes_shown([scene], in_video))
        changed: Change | None = None
        if pick.before is not None and ticked != bool(_scenes_shown([scene], before)):
            changed = "added" if ticked else "taken_out"
        rows.append(
            SceneRow(
                start=scene[0],
                end=scene[1],
                ticked=ticked,
                good=bool(_scenes_shown([scene], good)),
                parts=_shown_in(pick.parts, scene) if ticked and pick.ticked else [],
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
            parts=pick.parts,
            why=pick.why,
            by=_by(pick),
            changed=_clip_change(known, file, pick),
            in_cut=file.id in (known.cut or {}),
        )
        split = file.kind == "photo" or known.found(file) is not None
        rows[file.id] = ClipRows(row, split, _scene_rows(known, file, pick))
    return rows


def pick_rows(folder: Folder, read: Reading = strictly) -> dict[str, PickRow]:
    return {id: rows.pick for id, rows in clip_rows(folder, read).items()}


def scene_rows(folder: Folder, read: Reading = strictly) -> dict[str, list[SceneRow]]:
    return {id: rows.scenes for id, rows in clip_rows(folder, read).items()}


def _waiting(picks: dict[str, Pick]) -> list[str]:
    return [id for id, pick in picks.items() if pick.before is not None]


def _named(file: File, part: Part) -> str:
    return f"{file.clip} {part[0]:g}-{part[1]:g} s"


def pick_gaps(folder: Folder, used: dict[str, list[Part]]) -> PickGaps:
    saved, left_out = _saved(folder).picks, left_out_files(folder)
    missing: list[str] = []
    taken_out: list[str] = []
    for file in clips(folder):
        if not (pick := saved.get(file.id)):
            continue
        shots, clip = used.get(file.id, []), str(file.clip)
        if pick.ticked and file.id not in left_out:
            if not pick.parts and not shots:
                missing.append(clip)
            missing += [
                _named(file, part)
                for part in pick.parts
                if not any(shows(shot, part) for shot in shots)
            ]
        if pick.ticked is False and shots:
            taken_out.append(clip)
        elif pick.ticked and pick.parts:
            unwanted = (
                _named(file, shot)
                for shot in shots
                if not any(shows(part, shot) for part in pick.parts)
            )
            taken_out += dict.fromkeys(unwanted)
    return PickGaps(missing=missing, taken_out=taken_out)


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


def _refuse_the_owners_ticks(
    saved: dict[str, Pick], files: list[File], ticked: bool
) -> None:
    clashes = [
        str(file.clip)
        for file in files
        if (pick := saved.get(file.id))
        and pick.actor in OWNER_ACTORS
        and pick.ticked is not None
        and pick.ticked != ticked
    ]
    if clashes:
        theirs = "unticked" if ticked else "ticked"
        raise UserError(
            f"The user {theirs} {and_joined(clashes)}, so nothing changed. Fix: leave "
            "that as it is, or add --asked only if the user asked for it in words"
        )


def _holds_the_owners_tick(pick: Pick) -> bool:
    saved_now = pick.actor in OWNER_ACTORS and pick.ticked is not None
    can_undo_to_it = pick.before_actor in OWNER_ACTORS and pick.before != "unset"
    return saved_now or can_undo_to_it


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
    if pick.actor in OWNER_ACTORS and pick.ticked and not pick.part_by_claude:
        return pick.parts or [known.whole(file)]
    taken_out = pick.before_actor in OWNER_ACTORS and not pick.ticked
    if taken_out and pick.before_ticked and not pick.before_part_by_claude:
        return known.before(file, pick)
    return None


def _refuse_the_owners_parts(
    known: _Clips, saved: dict[str, Pick], targets: list[tuple[File, list[Part]]]
) -> None:
    clashes = [
        str(file.clip)
        for file, target in targets
        if (pick := saved.get(file.id))
        and (owners := _owners_stretches(known, file, pick)) is not None
        and known.tidy(file, target) != known.tidy(file, owners)
    ]
    if clashes:
        raise UserError(
            f"The user chose the part of {and_joined(clashes)}, so nothing changed. "
            "Fix: leave that as it is, or add --asked only if the user asked for it "
            "in words"
        )


def _remember_before(
    known: _Clips, file: File, pick: Pick, was: list[Part], left_out: bool
) -> None:
    names: dict[bool | None, Was] = {v: k for k, v in WAS_TICKED.items()}
    pick.before = names[pick.ticked]
    pick.before_actor, pick.before_parts = pick.actor, known.saved_parts(file, was)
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
    pick.parts = pick.before_parts if pick.ticked else []
    pick.why, pick.part_by_claude = None, pick.before_part_by_claude
    pick.forget_before()


def _ticked_by_claude(
    known: _Clips,
    file: File,
    pick: Pick,
    target: list[Part],
    by_parts: bool,
    why: str | None,
) -> bool:
    scenes, left_out = known.scenes(file), file.id in known.left_out
    leave_out = False
    if pick.before is not None and _same_tiles(
        scenes, target, known.before(file, pick)
    ):
        leave_out = left_out = pick.before_left_out
        _put_back(known, file, pick)
        if not (by_parts or why):
            return leave_out
    was = [] if left_out else known.ticked(file, pick)
    if pick.before is None and not _same_tiles(scenes, target, was):
        _remember_before(known, file, pick, was, left_out)
    same = pick.ticked == bool(target)
    if not (same and pick.actor in OWNER_ACTORS):
        pick.actor = actor()
    pick.why = why or (pick.why if same else None)
    pick.ticked = bool(target)
    parts = known.saved_parts(file, target)
    if by_parts and target and parts != pick.parts:
        pick.part_by_claude = True
    pick.parts = parts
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
    pick.ticked = bool(target)
    if by_parts:
        pick.part_by_claude = False
    pick.parts = known.saved_parts(file, target)
    pick.actor = actor()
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
    *,
    by_parts: bool,
    why: str | None = None,
    asked: bool = False,
) -> list[str]:
    with _changed(folder) as saved:
        claude = actor() == "claude"
        known = _Clips(folder)
        targets = [
            (file, target(known, file, saved.get(file.id, Pick()))) for file in files
        ]
        if claude and not asked:
            if ticked or not by_parts:
                _refuse_the_owners_ticks(saved, files, ticked)
            if by_parts:
                _refuse_the_owners_parts(known, saved, targets)
        if ticked:
            _bring_back(folder, files)
        leave_out = []
        for file, stretches in targets:
            pick = saved.setdefault(file.id, Pick())
            if not claude:
                _ticked_by_owner(known, file, pick, stretches, by_parts, why)
            elif _ticked_by_claude(known, file, pick, stretches, by_parts, why):
                leave_out.append(str(file.clip))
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
        now = known.in_video(file, pick)
        if wanted:
            if not ticked:
                return _without(known.scenes(file), now, wanted)
            return _with(now, wanted) if also else sorted(wanted)
        if not ticked:
            return []
        if pick.ticked:
            return pick.parts or [known.whole(file)]
        if actor() == "claude" and pick.before is not None and pick.before_ticked:
            return known.before(file, pick)
        return [known.whole(file)]

    return _save_ticks(
        folder, files, ticked, target, by_parts=bool(wanted), why=why, asked=asked
    )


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
        now, scenes = known.in_video(file, pick), wanted[file.id]
        if not ticked:
            return _without(known.scenes(file), now, scenes)
        if trimmed:
            return _with(_without(known.scenes(file), now, scenes), [trimmed])
        return _with(now, scenes)

    return _save_ticks(folder, files, ticked, target, by_parts=True)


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
                _with(now, wanted)
                if good
                else _without(known.scenes(file), now, wanted)
            )
            pick.good = bool(stretches)
            pick.good_parts = known.saved_parts(file, stretches)
    return [str(file.clip) for file in files]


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
        _leave_out(folder, _names_of(folder, left_out))
    return _names_of(folder, waiting)


def see_changes(folder: Folder) -> list[str]:
    refuse_claude("Only the user marks your changes as seen. Fix: leave them.")
    with _changed(folder) as saved:
        waiting = _waiting(saved)
        for id in waiting:
            saved[id].forget_before()
    return _names_of(folder, waiting)
