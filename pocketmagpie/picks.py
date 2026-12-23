from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import AwareDatetime, Field

from pocketmagpie.assemble import Revision, last_revision, used_files
from pocketmagpie.moments import moment_actions
from pocketmagpie.notes import checked_text, clip_file
from pocketmagpie.pipeline import set_settings
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import clips, left_out_files
from pocketmagpie.scan import File
from pocketmagpie.state import (
    OWNER_ACTORS,
    Folder,
    Seconds,
    State,
    UserError,
    actor,
    and_joined,
    locked,
    refuse_claude,
)

WHY_LENGTH = 200

Was = Literal["ticked", "unticked", "unset"]
WAS_TICKED: dict[Was, bool | None] = {"ticked": True, "unticked": False, "unset": None}
Part = tuple[Seconds, Seconds]


class Pick(State):
    ticked: bool | None = None
    good: bool | None = None
    part: Part | None = None
    why: str | None = None
    actor: str | None = None
    at: AwareDatetime | None = None
    before: Was | None = None
    before_actor: str | None = None
    before_part: Part | None = None

    def forget_before(self) -> None:
        self.before = self.before_actor = self.before_part = None


class Picks(State):
    picks: dict[str, Pick] = Field(default_factory=dict)


class PickRow(State):
    clip: str
    ticked: bool
    good: bool
    part: Part | None
    why: str | None
    by: Literal["you", "claude"] | None
    changed: Literal["added", "taken_out"] | None
    in_cut: bool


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


class Defaults(NamedTuple):
    in_cut: set[str]
    good: set[str]
    has_cut: bool
    left_out: set[str]

    def is_good(self, file: str, pick: Pick) -> bool:
        return pick.good if pick.good is not None else file in self.good

    def default_tick(self, file: str, pick: Pick) -> bool:
        return file in self.in_cut if self.has_cut else self.is_good(file, pick)

    def is_ticked(self, file: str, pick: Pick) -> bool:
        if file in self.left_out:
            return False
        return pick.ticked if pick.ticked is not None else self.default_tick(file, pick)


def _path(folder: Folder) -> Path:
    return folder.state / "picks.json"


def _saved(folder: Folder) -> Picks:
    return Picks.load(_path(folder)) if _path(folder).exists() else Picks()


@contextmanager
def _changed(folder: Folder) -> Iterator[dict[str, Pick]]:
    with locked(folder.state / "stamps/picks.lock"):
        saved = _saved(folder)
        yield saved.picks
        saved.save(_path(folder))


def _defaults(folder: Folder) -> Defaults:
    cut = last_revision(folder)
    return Defaults(
        in_cut=used_files(cut) if cut else set(),
        good={moment.file for moment in moment_actions(folder)},
        has_cut=cut is not None,
        left_out=left_out_files(folder),
    )


def _by(pick: Pick) -> Literal["you", "claude"] | None:
    if pick.ticked is None:
        return None
    return "claude" if pick.actor == "claude" else "you"


def _change(pick: Pick) -> Literal["added", "taken_out"] | None:
    if pick.before is None:
        return None
    return "added" if pick.ticked else "taken_out"


def pick_rows(folder: Folder) -> dict[str, PickRow]:
    saved, defaults = _saved(folder).picks, _defaults(folder)
    rows = {}
    for file in clips(folder):
        assert file.clip
        pick = saved.get(file.id, Pick())
        rows[file.id] = PickRow(
            clip=file.clip,
            ticked=defaults.is_ticked(file.id, pick),
            good=defaults.is_good(file.id, pick),
            part=pick.part,
            why=pick.why,
            by=_by(pick),
            changed=_change(pick),
            in_cut=file.id in defaults.in_cut,
        )
    return rows


def waiting_changes(folder: Folder) -> int:
    return sum(pick.before is not None for pick in _saved(folder).picks.values())


def pick_gaps(folder: Folder, revision: Revision) -> PickGaps:
    return gaps_in(folder, used_files(revision))


def gaps_in(folder: Folder, used: set[str]) -> PickGaps:
    saved, left_out = _saved(folder).picks, left_out_files(folder)
    found = [
        (file, saved[file.id].ticked) for file in clips(folder) if file.id in saved
    ]
    return PickGaps(
        missing=[
            str(file.clip)
            for file, ticked in found
            if ticked and file.id not in used and file.id not in left_out
        ],
        taken_out=[
            str(file.clip)
            for file, ticked in found
            if ticked is False and file.id in used
        ],
    )


def _files(folder: Folder, names: list[str]) -> list[File]:
    known = {file.clip: file for file in clips(folder)}
    for name in names:
        if name not in known:
            clip_file(folder, name)
            raise UserError(f"{name} is missing from the folder. Fix: pmag scan")
    return [known[name] for name in dict.fromkeys(names)]


def _checked_part(file: File, part: Part) -> Part:
    assert file.video
    start, end = round(part[0], 3), round(part[1], 3)
    if not 0 <= start < end <= file.video.duration:
        raise UserError(
            f"A part is between 0 and {file.video.duration:.2f} s, and starts before "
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


def _remember_before(pick: Pick, ticked: bool, default: bool) -> None:
    if pick.before is None:
        unchanged = pick.ticked == ticked or (pick.ticked is None and default == ticked)
        if not unchanged:
            names: dict[bool | None, Was] = {v: k for k, v in WAS_TICKED.items()}
            pick.before = names[pick.ticked]
            pick.before_actor, pick.before_part = pick.actor, pick.part


def _is_back(pick: Pick, ticked: bool, default: bool) -> bool:
    if pick.before == "unset":
        return ticked == default
    return pick.before is not None and ticked == WAS_TICKED[pick.before]


def _ticked_by_claude(
    pick: Pick, ticked: bool, default: bool, part: Part | None, why: str | None
) -> None:
    if _is_back(pick, ticked, default):
        pick.ticked = WAS_TICKED[pick.before or "unset"]
        pick.actor, pick.part = pick.before_actor, pick.before_part
        pick.why = None
        pick.forget_before()
        return
    _remember_before(pick, ticked, default)
    same = pick.ticked == ticked
    if not (same and pick.actor in OWNER_ACTORS):
        pick.actor, pick.at = actor(), datetime.now().astimezone()
    pick.why = why or (pick.why if same else None)
    pick.ticked = ticked
    pick.part = (part or pick.part) if ticked else None


def _ticked_by_owner(
    pick: Pick, ticked: bool, part: Part | None, why: str | None
) -> None:
    pick.why = why or (pick.why if pick.ticked == ticked else None)
    pick.ticked = ticked
    pick.part = (part or pick.part) if ticked else None
    pick.actor, pick.at = actor(), datetime.now().astimezone()
    pick.forget_before()


def _bring_back(folder: Folder, files: list[File]) -> None:
    left_out = project_settings(folder).exclude_clips
    back = {file.clip for file in files}
    if back & set(left_out):
        kept = [clip for clip in left_out if clip not in back]
        set_settings(folder, {"exclude_clips": kept}, "picks tick")


def tick(
    folder: Folder,
    names: list[str],
    ticked: bool,
    *,
    part: Part | None = None,
    why: str | None = None,
    asked: bool = False,
) -> list[str]:
    files = _files(folder, names)
    if (part or why is not None) and len(files) != 1:
        raise UserError("--part and --why are about one clip. Fix: name one clip")
    part = part and _checked_part(files[0], part)
    if why is not None:
        why = checked_text(why, WHY_LENGTH, "A reason", minimum=1)
    with _changed(folder) as saved:
        claude = actor() == "claude"
        if claude and not asked:
            _refuse_the_owners_ticks(saved, files, ticked)
        defaults = _defaults(folder)
        if ticked:
            _bring_back(folder, files)
        for file in files:
            pick = saved.setdefault(file.id, Pick())
            if claude:
                default = defaults.default_tick(file.id, pick)
                if file.id in defaults.left_out:
                    default = False
                _ticked_by_claude(pick, ticked, default, part, why)
            else:
                _ticked_by_owner(pick, ticked, part, why)
    return [str(file.clip) for file in files]


def mark_good(folder: Folder, names: list[str], good: bool) -> list[str]:
    files = _files(folder, names)
    with _changed(folder) as saved:
        for file in files:
            saved.setdefault(file.id, Pick()).good = good
    return [str(file.clip) for file in files]


def _names_of(folder: Folder, ids: list[str]) -> list[str]:
    names = {file.id: str(file.clip) for file in clips(folder)}
    return sorted(names[id] for id in ids if id in names)


def undo_changes(folder: Folder) -> list[str]:
    with _changed(folder) as saved:
        waiting = [id for id, pick in saved.items() if pick.before is not None]
        for id in waiting:
            pick = saved[id]
            pick.ticked = WAS_TICKED[pick.before or "unset"]
            pick.actor = None if pick.ticked is None else pick.before_actor
            pick.part, pick.why = pick.before_part, None
            pick.forget_before()
    return _names_of(folder, waiting)


def see_changes(folder: Folder) -> list[str]:
    refuse_claude("Only the user marks your changes as seen. Fix: leave them.")
    with _changed(folder) as saved:
        waiting = [id for id, pick in saved.items() if pick.before is not None]
        for id in waiting:
            saved[id].forget_before()
    return _names_of(folder, waiting)
