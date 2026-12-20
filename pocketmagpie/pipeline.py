import re
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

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
from pocketmagpie.notes import clip_notes
from pocketmagpie.presets import check_formats, presets, with_vibe
from pocketmagpie.project import (
    ProjectSettings,
    change_settings,
    parse_settings,
    project_folder,
    project_settings,
)
from pocketmagpie.proxies import clips, make_proxies, proxies_step
from pocketmagpie.recipes import (
    Known,
    Recipe,
    changed_inputs,
    changed_surroundings,
    find,
    full_hash,
)
from pocketmagpie.render import (
    Rendered,
    _render,
    render,
    render_inputs,
    render_step,
)
from pocketmagpie.scan import scan, scan_step
from pocketmagpie.song import add_song, analyse_song, song_step
from pocketmagpie.sound.levels import Mix
from pocketmagpie.state import (
    Activity,
    Folder,
    State,
    Step,
    StepStatus,
    UserError,
    activities,
    empty_place,
    fingerprint,
    locked,
    replace_file,
)
from pocketmagpie.tools import run_tool


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    project: dict[str, StepStatus]
    approvals: list[Approval]
    jobs: list[Job]
    next: str | None
    clips_without_notes: int | None
    sounds: list[str]


def complete(folder: Folder, changes: dict[str, Any]) -> dict[str, Any]:
    changes = with_vibe(changes)
    parse_settings(changes)
    check_formats(presets(folder), changes.get("formats") or [])
    return changes


def set_settings(
    folder: Folder,
    changes: dict[str, Any],
    command: str,
    save: bool = True,
) -> tuple[ProjectSettings, Revision | None]:
    changes = complete(folder, changes)
    place = project_folder(folder)
    with locked(place / "stamps/edit.lock"):
        old = project_settings(folder)
        cut = last_revision(folder)
        new = change_settings(folder, changes, save=False)
        _check_shots(folder, old, new)
        new = change_settings(folder, changes, save)
        if not save or not cut or cut.settings == new:
            return new, None
        names = ("beats.json", "waveform.json", "stamps/song.json")
        paths = [
            place / name for name in (*names, "stamps/assemble.json", "edits/head.json")
        ]
        before = {p: p.read_bytes() if p.exists() else None for p in paths}
        try:
            if same_cut(cut.settings, new):
                return new, add_revision(folder, cut, command, cut.clips)
            return new, assemble(folder, command)
        except BaseException:
            old.save(place / "project.json")
            for path, content in before.items():
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    replace_file(path, content)
            raise


def _check_shots(folder: Folder, old: ProjectSettings, new: ProjectSettings) -> None:
    def named(settings: ProjectSettings) -> tuple[set[str], set[str]]:
        heroes = (hero.partition("@")[0] for hero in settings.hero_shots)
        return {*heroes, *settings.must_include}, {*settings.exclude}

    (wanted, excluded), before = named(new), named(old)
    added = (
        (wanted | excluded | {*new.ratings}) - before[0] - before[1] - {*old.ratings}
    )
    if added:
        known = {shot.id for shot in load_shots(folder).shots}
        if unknown := sorted(added - known):
            raise UserError(f"There is no shot {', '.join(unknown)}. Fix: pmag shots")
    both = sorted(wanted & excluded)
    if both and (wanted, excluded) != before:
        raise UserError(
            f"{', '.join(both)} can't be excluded and also be in hero_shots or "
            "must_include. Fix: take it out of one of them"
        )


def make_reel(
    folder: Folder,
    *,
    song: Path | None,
    changes: dict[str, Any],
) -> Rendered:
    scanned = scan(folder)
    if song:
        add_song(folder, song)
    if song_step(folder).status(needs={}).status != "ready":
        analyse_song(folder)
    make_proxies(folder)
    shots = analyse(folder)
    set_settings(folder, changes, "make-reel")
    if assemble_step(folder).status(needs={}).status != "ready":
        assemble(folder)
    draft = render(folder, final=False)
    colours = colour.warnings(folder, clips(folder), shots.tones)
    unread = [
        f"{path} can't be read: {why}" for path, why in scanned.unreadable.items()
    ]
    warnings = unread + colours + draft.warnings
    return Rendered(files=draft.files, warnings=warnings)


def _steps(folder: Folder) -> dict[str, Step]:
    return {
        "proxies": proxies_step(folder),
        "analyse": analyse_step(folder),
        "song": song_step(folder),
        "assemble": assemble_step(folder),
        "draft": render_step(folder, final=False),
        "final": render_step(folder, final=True),
    }


NEEDS = {
    "proxies": ["scan"],
    "analyse": ["proxies"],
    "song": [],
    "assemble": ["analyse", "song"],
    "draft": ["assemble"],
    "final": ["assemble"],
}


def _changed(step: Step) -> bool:
    try:
        return bool((stamp := step.stamp()) and step.changes(stamp))
    except UserError:
        return True


def current_cut(folder: Folder) -> tuple[Revision, str] | None:
    with suppress(UserError):
        cut = load_revision(folder)
        now = render_step(folder, final=True).inputs()
        if now["revision"] == fingerprint(cut.fingerprinted()):
            return cut, fingerprint(now)
    return None


def _sound_lines(folder: Folder) -> list[str]:
    with suppress(UserError):
        cut = load_revision(folder)
        own = [
            f"clip {c.slot}: {c.sound:g} dB" for c in cut.clips if c.sound is not None
        ]
        cleaned = [
            f"clip {c.slot}: {c.clean:g} dB of noise taken out"
            for c in cut.clips
            if c.clean is not None
        ]
        cut_low = [
            f"clip {c.slot}: sound below {c.low_cut:g} Hz cut"
            for c in cut.clips
            if c.low_cut is not None
        ]
        heard = [f"{use.sound} at {use.at:g} s" for use in cut.sounds]
        return own + cleaned + cut_low + heard + _mix_lines(cut.mix)
    return []


def _mix_lines(found: Mix) -> list[str]:
    lines = []
    if found.song_volume != 0:
        level = found.song_volume
        keyed = "keyed" if isinstance(level, list) else f"{level:g} dB"
        lines.append(f"song level: {keyed}")
    if found.duck:
        duck = found.duck
        lines.append(
            f"song ducked: threshold {duck.threshold:g} dB, ratio {duck.ratio:g}"
        )
    return lines


def _clips_without_notes(folder: Folder) -> int | None:
    try:
        return len(clip_notes(folder, missing=True))
    except UserError:
        return None


def status(folder: Folder) -> Status:
    steps = {"scan": scan_step(folder).status(needs={})}
    commands = {f"pmag {name}": step for name, step in steps.items()}
    found = dict(steps)
    asked = approvals(folder)
    requests = [each for each in asked if each.state == "pending"]
    useful = [each for each in asked if each.state == "approved"]
    jobs = []
    for name, step in _steps(folder).items():
        found[name] = step.status({need: found[need] for need in NEEDS[name]})
        if job := last_job(step):
            if job.state == "done" and _changed(step):
                job = job.move(JOB, "stale")
            jobs.append(job)
    cut = current_cut(folder) if requests else None
    useful += [
        each
        for each in requests
        if each.command != "render --final" or (cut and each.inputs == cut[1])
    ]
    project = {name: found[name] for name in NEEDS}
    for name, state in project.items():
        new_song = name == "song" and state.status == "missing"
        file = " <file>" if new_song else ""
        if name == "draft":
            commands["pmag render"] = state
        elif name != "final":
            commands[f"pmag {name}{file}"] = state
    waiting = (name for name, step in commands.items() if step.status != "ready")
    return Status(
        folder=str(folder.root),
        steps=steps,
        project=project,
        approvals=useful,
        jobs=jobs,
        next=next(waiting, None),
        clips_without_notes=_clips_without_notes(folder),
        sounds=_sound_lines(folder),
    )


class Cause(State):
    input: str
    at: datetime | None = None
    actor: str | None = None
    command: str | None = None


class Why(StepStatus):
    step: str
    ran_at: datetime | None
    actor: str | None
    causes: list[Cause]


def why(folder: Folder, step: str) -> Why:
    steps = {"scan": scan_step(folder)} | _steps(folder)
    if step not in steps:
        raise UserError(f"No step {step!r}. Choose from: {', '.join(steps)}")
    found = status(folder)
    state = (found.steps | found.project)[step]
    stamp = steps[step].stamp()
    log = activities(folder)
    return Why(
        **state.model_dump(),
        step=step,
        ran_at=stamp.ran_at if stamp else None,
        actor=stamp.actor if stamp else None,
        causes=[
            Cause(input=changed)
            if step == "scan"
            else _cause(log, changed, stamp.ran_at)
            for changed in steps[step].changes(stamp)
        ]
        if stamp
        else [],
    )


def _cause(log: list[Activity], input: str, since: datetime) -> Cause:
    logged = {
        "files": "library.json",
        "revision": "edits/head.json",
        "song.downbeat_offset": "settings.song",
        "clips": "library.json",
    }.get(input, "library.json" if re.fullmatch("c[0-9]+", input) else input)
    found = Cause(input=input)
    for entry in log[::-1]:
        for name in (logged, f"project/{logged}"):
            at = entry.changed.get(name)
            if at and at > (found.at or since):
                found = Cause(
                    input=input, at=at, actor=entry.actor, command=entry.command
                )
    return found


COMPARE_PIXELS = 64
COMPARE_SAMPLE_RATE = 16000
COMPARE_SECONDS = 600


class Rebuilt(State):
    video: str
    rebuilt: str
    identical: bool
    frames: tuple[int, int] | None
    picture_difference: float | None
    sound_difference: float | None
    warnings: list[str]


def _stale_inputs(folder: Folder, recipe: Recipe, fresh: bool) -> list[str]:
    cut = Revision.model_validate(recipe.revision)
    names = changed_inputs(folder, recipe, proxies=not fresh)
    now = render_inputs(folder, cut)
    for key in sorted(now.keys() | recipe.render.keys()):
        if recipe.render.get(key) != now.get(key):
            names.append("the song" if key == "audio/song.flac" else key)
    return list(dict.fromkeys(names))


def _pictures(path: Path) -> np.ndarray:
    scale = f"scale={COMPARE_PIXELS}:{COMPARE_PIXELS}"
    raw = run_tool(
        "ffmpeg",
        *("-i", path, "-an", "-vf", scale, "-pix_fmt", "gray", "-f", "rawvideo"),
        timeout=COMPARE_SECONDS,
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, COMPARE_PIXELS * COMPARE_PIXELS)


def _sound(path: Path) -> np.ndarray:
    raw = run_tool(
        "ffmpeg",
        *("-i", path, "-vn", "-ac", "1", "-ar", str(COMPARE_SAMPLE_RATE)),
        *("-f", "f32le"),
        timeout=COMPARE_SECONDS,
    )
    return np.frombuffer(raw, np.float32)


def _picture_difference(a: np.ndarray, b: np.ndarray) -> float:
    both = min(len(a), len(b))
    if not both:
        return 0.0
    gaps = np.abs(a[:both].astype(np.int16) - b[:both].astype(np.int16))
    return float(gaps.mean(axis=1).max())


def _sound_difference(a: np.ndarray, b: np.ndarray) -> float:
    both = min(len(a), len(b))
    return float(np.abs(a[:both] - b[:both]).max()) if both else 0.0


def rebuild(folder: Folder, target: str, fresh: bool) -> Rebuilt:
    recipe = find(folder, target)
    if isinstance(recipe, Known):
        raise UserError(
            f"{recipe.name} has no recipe: it was made before recipes were kept. "
            "Fix: render it again"
        )
    video = recipe.video
    if stale := _stale_inputs(folder, recipe, fresh):
        raise UserError(
            f"{video.name} can't be rebuilt: {', '.join(stale)} changed since it was "
            "made. Fix: put them back as they were, or render a new video"
        )
    warnings = [
        f"{each.place} was {each.a} and is now {each.b}."
        for each in changed_surroundings(recipe)
    ]
    cut = Revision.model_validate(recipe.revision)
    if fresh:
        empty_place(folder, "cache")
        if not video.final:
            empty_place(folder, "proxies")
            make_proxies(folder)
    place = folder.state / "renders/rebuilt"
    place.mkdir(parents=True, exist_ok=True)
    (place / video.name).unlink(missing_ok=True)
    step = render_step(folder, final=video.final)
    with locked(step.lock):
        made, more = _render(
            folder, cut, video.format, lambda: None, final=video.final, into=place
        )
    warnings += more
    kept = folder.root / video.path
    identical = full_hash(folder, made) == video.sha256
    frames = pictures = sound = None
    if not identical and kept.is_file():
        before, after = _pictures(kept), _pictures(made)
        frames = (len(before), len(after))
        pictures = _picture_difference(before, after)
        sound = _sound_difference(_sound(kept), _sound(made))
    elif not identical:
        warnings.append(f"{video.path} is gone, so only its hash was compared.")
    return Rebuilt(
        video=video.name,
        rebuilt=str(made),
        identical=identical,
        frames=frames,
        picture_difference=pictures,
        sound_difference=sound,
        warnings=warnings,
    )
