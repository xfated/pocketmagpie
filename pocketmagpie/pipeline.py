import re
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import Field

from pocketmagpie import colour
from pocketmagpie.analyse import (
    Shot,
    Shots,
    analyse,
    analyse_step,
    analysed,
    load_shots,
)
from pocketmagpie.assemble import (
    Revision,
    add_revision,
    assemble,
    assemble_step,
    last_revision,
    load_revision,
    refuse_unread_change,
    same_cut,
    uses_left_out,
)
from pocketmagpie.layout import name_in_new_layout
from pocketmagpie.machines import (
    JOB,
    Approval,
    Job,
    Pieces,
    approvals,
    cancellable,
    failed_before_a_newer_draft,
    is_vetting,
    last_job,
    pieces_made,
    turn_at_rendering,
)
from pocketmagpie.notes import clip_notes, require_agreed_story, waiting_fields
from pocketmagpie.presets import check_formats, presets, with_vibe
from pocketmagpie.project import (
    ProjectSettings,
    change_settings,
    empty_what_a_render_reuses,
    parse_settings,
    project_settings,
    workflow_of_video,
)
from pocketmagpie.proxies import clips, left_out_files, make_proxies, proxies_step
from pocketmagpie.questions import Waiting, questions
from pocketmagpie.questions import waiting as waiting_questions
from pocketmagpie.recipes import (
    CLIPS_KEY,
    SONG_KEY,
    Recipe,
    changed_input_names,
    changed_surroundings,
    compare_videos,
    find_recipe,
    full_hash,
    missing_proxies,
    video_to_compare,
)
from pocketmagpie.render import (
    Rendered,
    render,
    render_cut,
    render_inputs,
    render_step,
)
from pocketmagpie.scan import ScanResult, scan, scan_step
from pocketmagpie.song import analyse_song, song_step
from pocketmagpie.songs import known_beats, take
from pocketmagpie.sound.levels import Mix
from pocketmagpie.state import (
    Activity,
    Folder,
    State,
    Step,
    StepStatus,
    UserError,
    activities,
    clip_fix,
    empty_folder,
    fingerprint,
    locked,
    refuse_claude,
    replace_file,
)


class Status(State):
    folder: str
    steps: dict[str, StepStatus]
    project: dict[str, StepStatus]
    approvals: list[Approval]
    jobs: list[Job]
    pieces: Pieces | None = Field(default=None, exclude_if=lambda found: found is None)
    next: str | None
    clips_without_a_written_note: int | None
    sounds: list[str]
    questions: Waiting | None = Field(
        default=None, exclude_if=lambda found: found is None
    )
    vetting: bool = Field(default=False, exclude_if=lambda vetting: not vetting)
    brief_waiting: list[str] = Field(default=[], exclude_if=lambda found: not found)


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
    place = folder.artifacts
    with locked(place / "stamps/edit.lock"):
        old = project_settings(folder)
        cut = last_revision(folder)
        new = change_settings(folder, changes, save=False)
        _check_shots(folder, old, new)
        if save and cut and cut.settings != new:
            refuse_unread_change(folder)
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


def replaced_places(
    folder: Folder, before: Revision | None, after: Revision | None
) -> list[int]:
    if not before or not after or after.revision == before.revision:
        return []
    left_out = set(project_settings(folder).exclude_clips)
    names = {file.id: file.clip for file in clips(folder)}
    return [
        number
        for number, clip in enumerate(before.clips, 1)
        if names.get(clip.file) in left_out
    ]


class Removed(NamedTuple):
    insets: list[int]
    collages: list[int]


def removed_overlays(
    folder: Folder, before: Revision | None, after: Revision | None
) -> Removed:
    if not before or not after or after.revision == before.revision:
        return Removed([], [])
    return Removed(
        *uses_left_out(before.insets, before.collages, left_out_files(folder))
    )


def _refuse_photo_shots(folder: Folder, wanted: list[Shot]) -> None:
    photos = {file.id for file in clips(folder) if file.kind == "photo"}
    for shot in wanted:
        if shot.file in photos:
            raise UserError(
                f"{shot.id} is from a photo, so assemble doesn't place it. "
                "Fix: place it with pmag build or pmag edit swap"
            )


def named(settings: ProjectSettings) -> tuple[set[str], set[str]]:
    heroes = (hero.partition("@")[0] for hero in settings.hero_shots)
    return {*heroes, *settings.must_include}, {*settings.exclude}


def _check_shots(folder: Folder, old: ProjectSettings, new: ProjectSettings) -> None:
    (wanted, excluded), before = named(new), named(old)
    added = (
        (wanted | excluded | {*new.ratings}) - before[0] - before[1] - {*old.ratings}
    )
    newly_wanted = wanted - before[0]
    if added or newly_wanted:
        shots = {shot.id: shot for shot in load_shots(folder).shots}
        if unknown := sorted(added - shots.keys()):
            raise UserError(f"There is no shot {', '.join(unknown)}. Fix: pmag shots")
        _refuse_photo_shots(
            folder, [shots[id] for id in sorted(newly_wanted) if id in shots]
        )
    both = sorted(wanted & excluded)
    if both and (wanted, excluded) != before:
        raise _excluded_and_wanted(both)
    _check_clips_left_out(folder, old, new)


def _excluded_and_wanted(shots: list[str]) -> UserError:
    return UserError(
        f"{', '.join(shots)} can't be excluded and also be in hero_shots or "
        "must_include. Fix: take it out of one of them"
    )


def _check_clips_left_out(
    folder: Folder, old: ProjectSettings, new: ProjectSettings
) -> None:
    if not new.exclude_clips:
        return
    names = {str(file.clip) for file in clips(folder)}
    if unknown := sorted(set(new.exclude_clips) - set(old.exclude_clips) - names):
        raise UserError(
            f"{', '.join(unknown)} isn't a clip. Fix: {clip_fix(sorted(names))}"
        )
    if not named(new)[0]:
        return
    if not analysed(folder):
        return
    owners = {file.id: file.clip for file in clips(folder)}
    shots = {shot.id: owners.get(shot.file) for shot in load_shots(folder).shots}

    def wanted_from_left_out(settings: ProjectSettings) -> list[str]:
        wanted = named(settings)[0]
        return sorted(id for id in wanted if shots.get(id) in settings.exclude_clips)

    if (stuck := wanted_from_left_out(new)) and stuck != wanted_from_left_out(old):
        raise _excluded_and_wanted(stuck)


class Prepared(NamedTuple):
    scanned: ScanResult
    shots: Shots


def prepare(
    folder: Folder, place_song: Callable[[Folder], object] | None = None
) -> Prepared:
    scanned = scan(folder)
    if place_song:
        place_song(folder)
    if song_step(folder).status(needs={}).status != "ready":
        analyse_song(folder, partial(known_beats, folder))
    make_proxies(folder)
    return Prepared(scanned, analyse(folder))


def make_reel(
    folder: Folder,
    *,
    song: Path | None,
    changes: dict[str, Any],
) -> Rendered:
    require_agreed_story(folder)
    scanned, shots = prepare(
        folder, partial(take, source=song, name=None) if song else None
    )
    set_settings(folder, changes, "make-reel")
    if assemble_step(folder).status(needs={}).status != "ready":
        assemble(folder)
    draft = render(folder, final=False)
    colours = colour.warnings(folder, clips(folder), shots.tones)
    unread = [
        f"{path} can't be read: {why}" for path, why in scanned.unreadable.items()
    ]
    warnings = unread + colours + draft.warnings
    return Rendered(files=draft.files, revision=draft.revision, warnings=warnings)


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


SOUND_EDGE_LINES = {
    "sound_before": "starts {} s before the picture",
    "sound_after": "carries on {} s after the picture",
    "sound_fade_in": "fades in over {} s",
    "sound_fade_out": "fades out over {} s",
}


VOICES_LINES = {"out": "voices taken out", "only": "only the voice kept"}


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
        voiced = [
            f"clip {c.slot}: {VOICES_LINES[c.voices]}"
            for c in cut.clips
            if c.voices is not None
        ]
        edges = [
            f"clip {c.slot}: sound {words.format(f'{seconds:g}')}"
            for c in cut.clips
            for name, words in SOUND_EDGE_LINES.items()
            if (seconds := getattr(c, name)) is not None
        ]
        heard = [f"{use.sound} at {use.at:g} s" for use in cut.sounds]
        return own + cleaned + cut_low + voiced + edges + heard + _mix_lines(cut.mix)
    return []


def _mix_lines(found: Mix) -> list[str]:
    lines = []
    if found.song_volume != 0:
        level = found.song_volume
        keyed = "keyed" if isinstance(level, list) else f"{level:g} dB"
        lines.append(f"song level: {keyed}")
    if (muffled := found.song_muffled) != 0:
        amount = "keyed" if isinstance(muffled, list) else f"{muffled:g}"
        lines.append(f"song muffled: {amount} above {found.muffled_above:g} Hz")
    if found.duck:
        duck = found.duck
        lines.append(
            f"song ducked: threshold {duck.threshold:g} dB, ratio {duck.ratio:g}"
        )
    return lines


def _clips_without_a_written_note(folder: Folder) -> int | None:
    try:
        return len(clip_notes(folder, missing=True))
    except UserError:
        return None


def status(folder: Folder) -> Status:
    steps = {"scan": scan_step(folder).status(needs={})}
    commands = {f"pmag {name}": step for name, step in steps.items()}
    found = dict(steps)
    asked = approvals(folder)
    jobs = []
    pieces = None
    for name, step in _steps(folder).items():
        found[name] = step.status({need: found[need] for need in NEEDS[name]})
        if (job := last_job(step)) and not failed_before_a_newer_draft(step, job):
            if job.state == "done" and _changed(step):
                job = job.move(JOB, "stale")
            jobs.append(job)
            if job.state == "running":
                pieces = pieces or pieces_made(step)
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
        approvals=[each for each in asked if each.state in ("approved", "pending")],
        jobs=jobs,
        pieces=pieces,
        next=next(waiting, None),
        clips_without_a_written_note=_clips_without_a_written_note(folder),
        sounds=_sound_lines(folder),
        questions=waiting_questions(questions(folder)),
        vetting=is_vetting(_steps(folder)["draft"].stamps),
        brief_waiting=waiting_fields(folder),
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
    own = folder.artifacts.relative_to(folder.state).as_posix()
    return Why(
        **state.model_dump(),
        step=step,
        ran_at=stamp.ran_at if stamp else None,
        actor=stamp.actor if stamp else None,
        causes=[
            Cause(input=changed)
            if step == "scan"
            else _cause(log, changed, stamp.ran_at, own)
            for changed in steps[step].changes(stamp)
        ]
        if stamp
        else [],
    )


def _cause(log: list[Activity], input: str, since: datetime, own: str) -> Cause:
    logged = {
        "files": "library.json",
        "revision": "edits/head.json",
        "song.downbeat_offset": "settings.song",
        "clips": "library.json",
    }.get(input, "library.json" if re.fullmatch("c[0-9]+", input) else input)
    shared = ("library.json", "shots.json")
    place = "analysis" if logged in shared else own
    found = Cause(input=input)
    for entry in log[::-1]:
        changed = {
            name_in_new_layout(name, set()): at for name, at in entry.changed.items()
        }
        for name in (logged, f"{place}/{logged}"):
            at = changed.get(name)
            if at and at > (found.at or since):
                found = Cause(
                    input=input, at=at, actor=entry.actor, command=entry.command
                )
    return found


class Rebuilt(State):
    video: str
    rebuilt: str
    identical: bool
    frames: tuple[int, int] | None
    picture_difference: float | None
    sound_difference: float | None
    warnings: list[str]


def _refuse_changed_inputs(folder: Folder, recipe: Recipe, now: dict[str, str]) -> None:
    kept = [each for each in recipe.inputs if each.role != "proxy"]
    names = changed_input_names(folder, kept)
    names += [
        key for key in _changed_keys(recipe, now) if key not in (SONG_KEY, CLIPS_KEY)
    ]
    if names:
        raise UserError(
            f"{recipe.video.name} can't be rebuilt: {', '.join(names)} changed since "
            "it was made. Fix: put them back as they were, or render a new video"
        )


def _changed_keys(recipe: Recipe, now: dict[str, str]) -> list[str]:
    before = recipe.render_fingerprints
    return sorted(
        key for key in before.keys() | now.keys() if before.get(key) != now.get(key)
    )


def _remake_missing_proxies(
    folder: Folder, recipe: Recipe, cut: Revision, now: dict[str, str]
) -> list[str]:
    if recipe.video.final:
        return []
    if missing_proxies(folder, cut):
        make_proxies(folder)
    proxies = [each for each in recipe.inputs if each.role == "proxy"]
    warnings = [
        f"{name} is not the one the video was made with, so the pictures may differ."
        for name in changed_input_names(folder, proxies)
    ]
    if CLIPS_KEY in _changed_keys(recipe, now):
        warnings.append(
            "The proxies are made with other settings now, so the draft can differ."
        )
    return warnings


def _render_again(
    folder: Folder, recipe: Recipe, cut: Revision
) -> tuple[Path, list[str]]:
    video = recipe.video
    place = folder.output / "rebuilt"
    step = render_step(folder, final=video.final)
    with cancellable(step.stamps), turn_at_rendering(folder, step):
        empty_folder(folder, place)
        place.mkdir(parents=True, exist_ok=True)
        return render_cut(folder, cut, video.format, final=video.final, into=place)


def _compared(
    folder: Folder,
    recipe: Recipe,
    cut: Revision,
    made: Path,
    kept: Path,
    warnings: list[str],
) -> Rebuilt:
    video = recipe.video
    identical = full_hash(folder, made) == video.sha256
    comparison = None
    if not identical and kept.is_file():
        length = sum(clip.length for clip in cut.clips)
        comparison = compare_videos(kept, made, length)
    elif not identical:
        warnings = [*warnings, f"{kept} is gone, so only its hash was compared."]
    return Rebuilt(
        video=video.name,
        rebuilt=str(made),
        identical=identical,
        frames=comparison.frames if comparison else None,
        picture_difference=comparison.picture_difference if comparison else None,
        sound_difference=comparison.sound_difference if comparison else None,
        warnings=warnings,
    )


def rebuild(folder: Folder, target: str, fresh: bool) -> Rebuilt:
    if fresh:
        refuse_claude(
            "Only the user empties the cache. Fix: ask them to run "
            "pmag recipe rebuild --fresh in their own terminal."
        )
    recipe = find_recipe(folder, target)
    folder = replace(folder, workflow=workflow_of_video(folder, recipe.video.name))
    cut = recipe.cut()
    now = render_inputs(folder, cut)
    _refuse_changed_inputs(folder, recipe, now)
    warnings = [
        f"{each.place} was {each.a} and is now {each.b}."
        for each in changed_surroundings(recipe)
    ]
    if fresh:
        empty_what_a_render_reuses(folder, proxies=not recipe.video.final)
    warnings += _remake_missing_proxies(folder, recipe, cut, now)
    made, more = _render_again(folder, recipe, cut)
    kept = video_to_compare(folder, target, recipe)
    return _compared(folder, recipe, cut, made, kept, warnings + more)
