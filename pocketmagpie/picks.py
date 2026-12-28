from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, NamedTuple

from pydantic import Field

from pocketmagpie.assemble import last_revision, used_files
from pocketmagpie.moments import moment_actions
from pocketmagpie.notes import checked_text, clip_file
from pocketmagpie.project import change_settings, project_settings
from pocketmagpie.proxies import clips, left_out_files
from pocketmagpie.scan import File
from pocketmagpie.state import (
    OWNER_ACTORS,
    Folder,
    Reading,
    Seconds,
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

Was = Literal["ticked", "unticked", "unset"]
WAS_TICKED: dict[Was, bool | None] = {"ticked": True, "unticked": False, "unset": None}
Part = tuple[Seconds, Seconds]


class Pick(State):
    ticked: bool | None = None
    good: bool | None = None
    part: Part | None = None
    why: str | None = None
    actor: str | None = None
    before: Was | None = None
    before_actor: str | None = None
    before_part: Part | None = None
    before_part_by_claude: bool = False
    before_ticked: bool = False
    before_left_out: bool = False
    part_by_claude: bool = False

    def forget_before(self) -> None:
        self.before = self.before_actor = self.before_part = None
        self.before_ticked = self.before_left_out = False
        self.before_part_by_claude = False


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
    return folder.artifacts / "picks.json"


def _saved(folder: Folder) -> Picks:
    return Picks.load(_path(folder)) if _path(folder).exists() else Picks()


@contextmanager
def _changed(folder: Folder) -> Iterator[dict[str, Pick]]:
    with locked(folder.artifacts / "stamps/picks.lock"):
        saved = _saved(folder)
        yield saved.picks
        saved.save(_path(folder))


def _defaults(folder: Folder, read: Reading = strictly) -> Defaults:
    cut = last_revision(folder)
    return Defaults(
        in_cut=used_files(cut) if cut else set(),
        good=read(lambda: {moment.file for moment in moment_actions(folder)}, set()),
        has_cut=cut is not None,
        left_out=left_out_files(folder),
    )


def _by(pick: Pick) -> Literal["you", "claude"] | None:
    return None if pick.ticked is None else said_by(pick.actor)


def _change(pick: Pick) -> Literal["added", "taken_out"] | None:
    if pick.before is None:
        return None
    return "added" if pick.ticked else "taken_out"


def pick_rows(folder: Folder, read: Reading = strictly) -> dict[str, PickRow]:
    saved = read(lambda: _saved(folder).picks, {})
    defaults = _defaults(folder, read)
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


def _waiting(picks: dict[str, Pick]) -> list[str]:
    return [id for id, pick in picks.items() if pick.before is not None]


def waiting_changes(folder: Folder) -> int:
    here = {file.id for file in clips(folder)}
    return len(here.intersection(_waiting(_saved(folder).picks)))


def pick_gaps(folder: Folder, used: set[str]) -> PickGaps:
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


def _owners_part(pick: Pick) -> Part | None:
    if pick.actor in OWNER_ACTORS and pick.ticked and not pick.part_by_claude:
        return pick.part
    taken_out = pick.before_actor in OWNER_ACTORS and not pick.ticked
    if taken_out and pick.before_ticked and not pick.before_part_by_claude:
        return pick.before_part
    return None


def _refuse_the_owners_parts(
    saved: dict[str, Pick], files: list[File], part: Part
) -> None:
    clashes = [
        str(file.clip)
        for file in files
        if (pick := saved.get(file.id)) and _owners_part(pick) not in (None, part)
    ]
    if clashes:
        raise UserError(
            f"The user chose the part of {and_joined(clashes)}, so nothing changed. "
            "Fix: leave that as it is, or add --asked only if the user asked for it "
            "in words"
        )


def _remember_before(pick: Pick, ticked: bool, was: bool, left_out: bool) -> None:
    if pick.before is None and was != ticked:
        names: dict[bool | None, Was] = {v: k for k, v in WAS_TICKED.items()}
        pick.before = names[pick.ticked]
        pick.before_actor, pick.before_part = pick.actor, pick.part
        pick.before_ticked, pick.before_left_out = was, left_out
        pick.before_part_by_claude = pick.part_by_claude


def _put_back(pick: Pick, default_now: bool) -> None:
    saved = WAS_TICKED[pick.before or "unset"]
    was = pick.before_ticked
    if saved is None and not pick.before_left_out and was != default_now:
        pick.ticked, pick.actor = was, actor()
    else:
        pick.ticked = saved
        pick.actor = None if saved is None else pick.before_actor
    pick.part, pick.why = pick.before_part, None
    pick.part_by_claude = pick.before_part_by_claude
    pick.forget_before()


def _ticked_by_claude(
    pick: Pick,
    ticked: bool,
    default_now: bool,
    left_out: bool,
    part: Part | None,
    why: str | None,
) -> bool:
    leave_out = False
    if pick.before is not None and ticked == pick.before_ticked:
        leave_out = left_out = pick.before_left_out
        _put_back(pick, default_now)
        if not (part or why):
            return leave_out
    was = not left_out and (default_now if pick.ticked is None else pick.ticked)
    _remember_before(pick, ticked, was, left_out)
    same = pick.ticked == ticked
    if not (same and pick.actor in OWNER_ACTORS):
        pick.actor = actor()
    pick.why = why or (pick.why if same else None)
    pick.ticked = ticked
    if part and part != pick.part:
        pick.part_by_claude = True
    pick.part = (part or pick.part) if ticked else None
    return leave_out


def _ticked_by_owner(
    pick: Pick, ticked: bool, part: Part | None, why: str | None
) -> None:
    pick.why = why or (pick.why if pick.ticked == ticked else None)
    pick.ticked = ticked
    if part:
        pick.part_by_claude = False
    pick.part = (part or pick.part) if ticked else None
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
            if ticked and part:
                _refuse_the_owners_parts(saved, files, part)
        defaults = _defaults(folder)
        if ticked:
            _bring_back(folder, files)
        leave_out = []
        for file in files:
            pick = saved.setdefault(file.id, Pick())
            if not claude:
                _ticked_by_owner(pick, ticked, part, why)
            elif _ticked_by_claude(
                pick,
                ticked,
                defaults.default_tick(file.id, pick),
                file.id in defaults.left_out,
                part,
                why,
            ):
                leave_out.append(str(file.clip))
        _leave_out(folder, leave_out)
    return [str(file.clip) for file in files]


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
                    saved[file.id] = Pick(good=pick.good)
        _leave_out(folder, leave_out)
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
        waiting = _waiting(saved)
        defaults = _defaults(folder)
        left_out = [id for id in waiting if saved[id].before_left_out]
        for id in waiting:
            _put_back(saved[id], defaults.default_tick(id, saved[id]))
        _leave_out(folder, _names_of(folder, left_out))
    return _names_of(folder, waiting)


def see_changes(folder: Folder) -> list[str]:
    refuse_claude("Only the user marks your changes as seen. Fix: leave them.")
    with _changed(folder) as saved:
        waiting = _waiting(saved)
        for id in waiting:
            saved[id].forget_before()
    return _names_of(folder, waiting)
