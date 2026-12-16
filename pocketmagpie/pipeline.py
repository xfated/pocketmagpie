"""The steps from a folder of clips to a reel, in order."""

import re
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from pocketmagpie import colour
from pocketmagpie.analyse import analyse, analyse_step, load_shots
from pocketmagpie.assemble import (
    Revision,
    add_revision,
    assemble,
    assemble_step,
    last_revision,
    load_revision,
    same_cut,
)
from pocketmagpie.machines import JOB, Approval, Job, approvals, last_job
from pocketmagpie.outings import (
    Outing,
    OutingSettings,
    change_settings,
    clip_notes,
    load_outings,
    outing_folder,
    outing_settings,
    outings_step,
    parse_settings,
    update_outings,
)
from pocketmagpie.presets import check_formats, presets, with_vibe
from pocketmagpie.proxies import clips, make_proxies, proxies_step
from pocketmagpie.render import Rendered, render, render_step
from pocketmagpie.scan import ScanResult, scan_step
from pocketmagpie.scan import scan as scan_files
from pocketmagpie.song import add_song, analyse_song, song_step
from pocketmagpie.state import (
    Activity,
    Folder,
    State,
    Step,
    StepStatus,
    UserError,
    activities,
    fingerprint,
    locked,
    replace_file,
)


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    outings: dict[str, dict[str, StepStatus]]
    approvals: list[Approval]  # That wait for the user, or can still be used.
    jobs: list[Job]  # The last draft and the last final of each outing.
    next: str | None
    clips_without_notes: int | None  # In all outings. None when notes.json is broken.


def scan(folder: Folder) -> ScanResult:
    """Index the files, and keep the outings up to date with them."""
    result = scan_files(folder)
    if (folder.state / "outings.json").exists():
        update_outings(folder)
    return result


def complete(folder: Folder, changes: dict[str, Any]) -> dict[str, Any]:
    """Add the settings of the vibe to these changes, and check them."""
    changes = with_vibe(changes)
    parse_settings(changes)
    check_formats(presets(folder), changes.get("formats") or [])
    return changes


def set_settings(
    folder: Folder,
    outing: Outing,
    changes: dict[str, Any],
    command: str,
    save: bool = True,
) -> tuple[OutingSettings, Revision | None]:
    """Change settings. If there is a cut, a new revision follows them."""
    changes = complete(folder, changes)
    place = outing_folder(folder, outing)
    # Other commands can't change the settings before the reel is cut.
    with locked(place / "stamps/edit.lock"):
        old = outing_settings(folder, outing)
        cut = last_revision(folder, outing)
        new = change_settings(folder, outing, changes, save=False)
        _check_shots(folder, outing, old, new)
        new = change_settings(folder, outing, changes, save)
        if not save or not cut or cut.settings == new:
            return new, None
        names = ("beats.json", "waveform.json", "stamps/song.json")
        paths = [
            place / name for name in (*names, "stamps/assemble.json", "edits/head.json")
        ]
        before = {p: p.read_bytes() if p.exists() else None for p in paths}
        try:
            if same_cut(cut.settings, new):
                # The clips stay as they are, with your edits.
                return new, add_revision(folder, outing, cut, command, cut.clips)
            return new, assemble(folder, outing, command)
        except BaseException:
            old.save(place / "outing.json")
            for path, content in before.items():
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    replace_file(path, content)
            raise


def _check_shots(
    folder: Folder, outing: Outing, old: OutingSettings, new: OutingSettings
) -> None:
    """Refuse settings that name a shot that doesn't exist, or exclude one you want."""

    def named(settings: OutingSettings) -> tuple[set[str], set[str]]:
        heroes = (hero.partition("@")[0] for hero in settings.hero_shots)
        return {*heroes, *settings.must_include}, {*settings.exclude}

    (wanted, excluded), before = named(new), named(old)
    added = (
        (wanted | excluded | {*new.ratings}) - before[0] - before[1] - {*old.ratings}
    )
    if added:
        known = {shot.id for shot in load_shots(folder, outing).shots}
        if unknown := sorted(added - known):
            raise UserError(
                f"There is no shot {', '.join(unknown)}. Fix: pmag shots {outing.id}"
            )
    both = sorted(wanted & excluded)
    if both and (wanted, excluded) != before:
        raise UserError(
            f"{', '.join(both)} can't be excluded and also be in hero_shots or "
            "must_include. Fix: take it out of one of them"
        )


def make_reel(
    folder: Folder,
    name: str,
    *,
    song: Path | None,
    changes: dict[str, Any],
) -> Rendered:
    """Run every step, up to a draft. Steps whose inputs are the same do nothing."""
    scanned = scan_files(folder)
    outing = update_outings(folder).find(name)
    if song:
        add_song(folder, outing, song)
    if song_step(folder, outing).status(needs={}).status != "ready":
        analyse_song(folder, outing)
    make_proxies(folder, outing)
    shots = analyse(folder, outing)
    set_settings(folder, outing, changes, "make-reel")
    if assemble_step(folder, outing).status(needs={}).status != "ready":
        assemble(folder, outing)  # It would undo edits, such as a move.
    draft = render(folder, outing, final=False)
    colours = colour.warnings(folder, clips(folder, outing), shots.tones)
    unread = [
        f"{path} can't be read: {why}" for path, why in scanned.unreadable.items()
    ]
    warnings = unread + colours + draft.warnings
    return Rendered(files=draft.files, warnings=warnings)


def _steps(folder: Folder, outing: Outing) -> dict[str, Step]:
    return {
        "proxies": proxies_step(folder, outing),
        "analyse": analyse_step(folder, outing),
        "song": song_step(folder, outing),
        "assemble": assemble_step(folder, outing),
        "draft": render_step(folder, outing, final=False),
        "final": render_step(folder, outing, final=True),
    }


NEEDS = {
    "proxies": ["outings"],
    "analyse": ["proxies"],
    "song": [],
    "assemble": ["analyse", "song"],
    "draft": ["assemble"],
    "final": ["assemble"],
}


def _changed(step: Step) -> bool:
    try:
        return bool((stamp := step.stamp()) and step.changes(stamp))
    except UserError:  # There is no cut any more.
        return True


def current_cut(folder: Folder, outing: Outing) -> tuple[Revision, str] | None:
    """The cut, and the fingerprint of a final render of it, which an answer is for."""
    with suppress(UserError):
        cut = load_revision(folder, outing)
        now = render_step(folder, outing, final=True).inputs()
        # The cut can change while this reads it, so check that it is the same one.
        if now["revision"] == fingerprint(cut.model_dump()):
            return cut, fingerprint(now)
    return None


def status(folder: Folder) -> Status:
    steps = {"scan": scan_step(folder).status(needs={})}
    steps["outings"] = outings_step(folder).status(needs={"scan": steps["scan"]})
    commands = {f"pmag {name}": step for name, step in steps.items()}
    outings = {}
    asked = approvals(folder)
    requests = [each for each in asked if each.state == "pending"]
    useful = [each for each in asked if each.state == "approved"]
    jobs = []
    if (folder.state / "outings.json").exists():
        for outing in load_outings(folder).outings:
            found = dict(steps)
            for name, step in _steps(folder, outing).items():
                found[name] = step.status({need: found[need] for need in NEEDS[name]})
                if job := last_job(step):
                    if job.state == "done" and _changed(step):
                        job = job.move(JOB, "stale")
                    jobs.append(job)
            mine = [each for each in requests if each.outing == outing.id]
            if mine and (cut := current_cut(folder, outing)):
                useful += [each for each in mine if each.inputs == cut[1]]
            outings[outing.id] = {name: found[name] for name in NEEDS}
            for name, state in outings[outing.id].items():
                new_song = name == "song" and state.status == "missing"
                file = " <file>" if new_song else ""
                if name == "draft":
                    commands[f"pmag render {outing.id}"] = state
                elif name != "final":  # Only made when you ask for it.
                    commands[f"pmag {name} {outing.id}{file}"] = state
    waiting = (name for name, step in commands.items() if step.status != "ready")
    without_notes: int | None = 0
    if outings:
        try:
            without_notes = len(clip_notes(folder, missing=True))
        except UserError:  # The notes commands say what is wrong.
            without_notes = None
    return Status(
        folder=str(folder.root),
        steps=steps,
        outings=outings,
        approvals=useful,
        jobs=jobs,
        next=next(waiting, None),
        clips_without_notes=without_notes,
    )


class Cause(State):
    """The last change of an input since the step ran. The rest is null if the log
    doesn't show one."""

    input: str
    at: datetime | None = None
    actor: str | None = None
    command: str | None = None


class Why(StepStatus):
    outing: str
    step: str
    ran_at: datetime | None
    actor: str | None
    causes: list[Cause]


def why(folder: Folder, name: str, step: str) -> Why:
    """Why a step has its status: what changed since it ran, when and by whom."""
    outing = load_outings(folder).find(name)
    steps = {"scan": scan_step(folder), "outings": outings_step(folder)}
    steps |= _steps(folder, outing)
    if step not in steps:
        raise UserError(f"No step {step!r}. Choose from: {', '.join(steps)}")
    found = status(folder)
    state = (found.steps | found.outings[outing.id])[step]
    stamp = steps[step].stamp()
    log = activities(folder)
    return Why(
        **state.model_dump(),
        outing=outing.id,
        step=step,
        ran_at=stamp.ran_at if stamp else None,
        actor=stamp.actor if stamp else None,
        causes=[
            # No command changes the files that a scan finds.
            Cause(input=changed)
            if step == "scan"
            else _cause(log, outing.id, changed, stamp.ran_at)
            for changed in steps[step].changes(stamp)
        ]
        if stamp
        else [],
    )


def _cause(log: list[Activity], outing: str, input: str, since: datetime) -> Cause:
    place = f"outings/{outing}"
    # Inputs that have another name in the log.
    logged = {
        "files": "library.json",
        "revision": "edits/head.json",
        "song.downbeat_offset": "settings.song",
        "clips": "files",
    }.get(input, "files" if re.fullmatch("c[0-9]+", input) else input)
    found = Cause(input=input)
    for entry in log[::-1]:
        for name in (logged, f"{place}/{logged}"):
            at = entry.changed.get(name)
            if at and at > (found.at or since):
                found = Cause(
                    input=input, at=at, actor=entry.actor, command=entry.command
                )
        match [*entry.changed][-2:]:
            case [old, new] if new == place:  # The last two changes of a rename.
                place = old
    return found
