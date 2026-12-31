import json
from collections.abc import Callable
from functools import partial
from typing import Any, NamedTuple

from pydantic import Field

from pocketmagpie import edit, effects, moves, pipeline, transitions
from pocketmagpie.assemble import (
    Revision,
    assemble,
    assemble_step,
    last_revision,
    load_revision,
    refuse_unread_change,
)
from pocketmagpie.effects import Use, magpie
from pocketmagpie.notes import require_agreed_story
from pocketmagpie.presets import check_formats, presets
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import clips
from pocketmagpie.recipes import (
    BOUND_SETTINGS,
    RECIPE_VERSION,
    BoundPart,
    Input,
    Recipe,
    all_cells,
    apply_command,
    assemble_command,
    bound_setting_values,
    cell_change,
    difference_lines,
    find_recipe,
    inset_change,
    preset_differences,
    revisions,
)
from pocketmagpie.render import render
from pocketmagpie.song import song_path
from pocketmagpie.songs import Kept, find_kept_file, take_kept
from pocketmagpie.sound import Placed
from pocketmagpie.sound.levels import Mix
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import Folder, Seconds, State, UserError, file_sha256, frame_at
from pocketmagpie.transitions import Then

READY = "ready"
RAN = "ran"
WOULD_RUN = "would run"
STEPS = ("scan", "proxies", "song", "analyse", "assemble", "draft")


class Dropped(State):
    what: str
    from_: Seconds = Field(alias="from")
    to: Seconds | None = None
    why: str


class Instruction(State):
    number: int
    step: int | None
    command: str
    actor: str | None
    rule: str
    original: list[BoundPart]
    taken_out: list[str] = Field(default_factory=list)


class Placement(NamedTuple):
    effects: list[Use]
    sounds: list[Placed]
    thens: dict[int, Then]
    moves: dict[int, list[dict[str, Any]]]
    softs: dict[int, Any]
    dropped: list[Dropped]


class Laid(State):
    effects: int
    sounds: int
    mix: bool
    transitions: int
    moves: int


class Applied(State):
    recipe: str
    steps: dict[str, str]
    settings: dict[str, list[str]]
    alternative: str | None = None
    revision: int | None = None
    laid: Laid | None = None
    dropped: list[Dropped] = Field(default_factory=list)
    instructions: list[Instruction]
    warnings: list[str]
    files: list[str] = Field(default_factory=list)


def _dropped(what: str, start: Seconds, end: Seconds | None, why: str) -> Dropped:
    return Dropped.model_validate({"what": what, "from": start, "to": end, "why": why})


def _lay_effects(
    uses: list[Use], old_end: int, new_length: Seconds, fps: float
) -> tuple[list[Use], list[Dropped]]:
    end = frame_at(new_length, fps)
    ends = f"the reel ends at {new_length:.1f} s"
    unseen = "it started after the end of the recipe's reel, where it was never seen"
    old_object = "it used an object of the old clip; add it again with a new object"
    old_spot = "it was placed on the old clip's picture; add a new one"
    kept: list[Use] = []
    dropped: list[Dropped] = []
    for number, use in enumerate(uses, 1):
        what = f"effect {number} {use.effect}"
        if use.settings.get("object") or use.settings.get("around"):
            dropped.append(_dropped(what, use.from_, use.to, old_object))
        elif use.effect == magpie.NAME:
            dropped.append(_dropped(what, use.from_, use.to, old_spot))
        elif frame_at(use.from_, fps) >= old_end:
            dropped.append(_dropped(what, use.from_, use.to, unseen))
        elif frame_at(use.from_, fps) >= end:
            dropped.append(_dropped(what, use.from_, use.to, ends))
        elif frame_at(use.to, fps) >= old_end:
            kept.append(use.model_copy(update={"to": round(new_length, 6)}))
        elif frame_at(use.to, fps) > end:
            dropped.append(_dropped(what, use.from_, use.to, ends))
        else:
            kept.append(use)
    return kept, dropped


def _lay_sounds(
    heard: list[Placed], new_length: Seconds, fps: float
) -> tuple[list[Placed], list[Dropped]]:
    ends = f"the reel ends at {new_length:.1f} s"
    kept: list[Placed] = []
    dropped: list[Dropped] = []
    for number, each in enumerate(heard, 1):
        if frame_at(each.at, fps) >= frame_at(new_length, fps):
            what = f"sound {number} {each.sound}"
            dropped.append(_dropped(what, each.at, None, ends))
        else:
            kept.append(each)
    return kept, dropped


def _lay_thens(
    thens: dict[int, Then], frames: list[tuple[int, int]], fps: float
) -> tuple[dict[int, Then], list[Dropped]]:
    cuts = {until: number for number, (_, until) in enumerate(frames[:-1])}
    kept: dict[int, Then] = {}
    dropped: list[Dropped] = []
    for frame, then in thens.items():
        if then.settings.get("object"):
            why = "it used an object of the old clip; add it again with a new object"
        elif frame not in cuts:
            why = "the new reel has no cut there"
        else:
            kept[cuts[frame]] = then
            continue
        what = f"{then.transition} transition"
        dropped.append(_dropped(what, round(frame / fps, 6), None, why))
    return kept, dropped


def _lay_on_shots[Setting](
    by_span: dict[tuple[int, int], Setting],
    frames: list[tuple[int, int]],
    fps: float,
    named: Callable[[Setting], list[str]],
) -> tuple[dict[int, Setting], list[Dropped]]:
    clips_by_span = {span: number for number, span in enumerate(frames)}
    why = "no shot of the new reel has the same time"
    kept: dict[int, Setting] = {}
    dropped: list[Dropped] = []
    for span, found in by_span.items():
        if span in clips_by_span:
            kept[clips_by_span[span]] = found
            continue
        dropped += [
            _dropped(what, round(span[0] / fps, 6), round(span[1] / fps, 6), why)
            for what in named(found)
        ]
    return kept, dropped


def _move_names(found: list[dict[str, Any]]) -> list[str]:
    return [f"move {each['move']}" for each in found]


def lay(
    spans: list[tuple[Seconds, Seconds]],
    parts: edit.ReelParts,
    new_length: Seconds,
    fps: float,
) -> Placement:
    frames = edit.frames_of(spans, fps)
    old_end = frame_at(parts.length, fps)
    laid_effects, lost_effects = _lay_effects(parts.effects, old_end, new_length, fps)
    laid_sounds, lost_sounds = _lay_sounds(parts.sounds, new_length, fps)
    laid_thens, lost_thens = _lay_thens(parts.thens, frames, fps)
    laid_moves, lost_moves = _lay_on_shots(parts.moves, frames, fps, _move_names)
    laid_softs, lost_softs = _lay_on_shots(parts.softs, frames, fps, lambda _: ["soft"])
    return Placement(
        laid_effects,
        laid_sounds,
        laid_thens,
        laid_moves,
        laid_softs,
        lost_effects + lost_sounds + lost_thens + lost_moves + lost_softs,
    )


def _with_placement(
    plan: dict[str, Any], placed: Placement, mix: Mix
) -> dict[str, Any]:
    shots = [dict(each) for each in plan["clips"]]
    for number, then in placed.thens.items():
        shots[number]["then"] = edit.printed_then(then)
    for number, found in placed.moves.items():
        shots[number]["moves"] = found
    for number, soft in placed.softs.items():
        shots[number]["soft"] = soft
    return plan | {
        "clips": shots,
        "effects": [edit.printed_effect(use, use.to, None) for use in placed.effects],
        "sounds": [edit.printed_sound(use, None) for use in placed.sounds],
        "mix": mix.model_dump(exclude_defaults=True),
    }


def _reel_span(part: BoundPart) -> str:
    if part.reel_to is None:
        return f"lands at {part.reel_from:g} s of the reel"
    return f"{part.reel_from:g} to {part.reel_to:g} s of the reel"


def _part_line(part: BoundPart) -> str:
    was = f"was {part.shot} {part.in_:g} to {part.out:g} s"
    where = _reel_span(part)
    if part.part == "clip":
        why = f", '{part.why or 'no reason given'}'"
        return f"Re-pick clip {part.number} ({where}): {was}{why}."
    if part.part == "inset":
        return f"Re-pick inset {part.number} ({where}): {was}."
    return f"Re-pick collage cell {part.number} ({where}): {was}."


def instruction_line(each: Instruction) -> str:
    said = [_part_line(part) for part in each.original] + each.taken_out
    return f"{each.number}. " + (" ".join(said) or f"Redo {each.command}: {each.rule}.")


def _named(recipe: Recipe, part: str, number: int) -> bool:
    return any(
        found.part == part and found.number == number
        for step in recipe.steps
        for found in step.bound
    )


def _unnamed_parts(recipe: Recipe, cut: Revision) -> list[tuple[str, BoundPart]]:
    found = [
        (rule, part)
        for number, each in enumerate(cut.insets, 1)
        for rule, part in [inset_change(number, each)]
        if not _named(recipe, "inset", number)
    ]
    return found + [
        (rule, part)
        for number, each in enumerate(all_cells(cut), 1)
        for rule, part in [cell_change(number, each)]
        if not _named(recipe, "cell", number)
    ]


def instructions_of(recipe: Recipe) -> list[Instruction]:
    found = [
        {
            "step": step.number,
            "command": step.command,
            "actor": step.actor,
            "rule": step.rule or "",
            "original": step.bound,
            "taken_out": step.taken_out,
        }
        for step in recipe.steps
        if step.name == "edit" and not step.carries_over
    ]
    cut = recipe.cut()
    rules = " ".join(str(each["rule"]) for each in found)
    found += [
        {
            "step": None,
            "command": f"set {name}",
            "actor": None,
            "rule": f"{name}: {text}",
            "original": [],
        }
        for name, text in bound_setting_values(cut).items()
        if f"{name}:" not in rules
    ]
    found += [
        {
            "step": None,
            "command": "inset" if part.part == "inset" else "collage",
            "actor": None,
            "rule": rule,
            "original": [part],
        }
        for rule, part in _unnamed_parts(recipe, cut)
    ]
    return [
        Instruction.model_validate({"number": n, **each})
        for n, each in enumerate(found, 1)
    ]


def _unknown(names: list[tuple[str, Callable[[str], object]]]) -> list[str]:
    unknown = set()
    for name, check in names:
        try:
            check(name)
        except UserError:
            unknown.add(name)
    return sorted(unknown)


def _unknown_code(cut: Revision) -> list[str]:
    return _unknown(
        [(use.effect, effects.find) for use in cut.effects]
        + [
            (use.move, moves.find)
            for uses in [*(c.moves for c in cut.clips), *(i.moves for i in cut.insets)]
            for use in uses
        ]
        + [(each.then.transition, transitions.find) for each in cut.clips]
    )


def _unknown_sounds(cut: Revision) -> list[str]:
    return _unknown([(use.sound, sounds.check) for use in cut.sounds])


def _song_input(recipe: Recipe) -> Input | None:
    return next((each for each in recipe.inputs if each.role == "song"), None)


def _kept_song(recipe: Recipe) -> Kept | None:
    made = _song_input(recipe)
    return find_kept_file(made.sha256, made.bytes) if made else None


def _problems(
    folder: Folder, recipe: Recipe, kept: Kept | None
) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if recipe.version > RECIPE_VERSION:
        found.append(
            (
                f"it was made by a newer pmag (recipe version {recipe.version})",
                "update pmag",
            )
        )
    if kept is None:
        found.append(
            (
                "its song is not in the song library",
                "ask the user to run pmag songs add <file> with that song",
            )
        )
    cut = recipe.cut()
    if code := _unknown_code(cut):
        found.append((f"this pmag does not know {', '.join(code)}", "update pmag"))
    if heard := _unknown_sounds(cut):
        found.append(
            (
                f"the sounds {', '.join(heard)} are not in the sound library",
                "ask the user to pmag sounds add them",
            )
        )
    try:
        check_formats(presets(folder), cut.settings.formats or [])
    except UserError as error:
        found.append(
            (
                str(error),
                "ask the user to add the format to the presets (pmag set-folder)",
            )
        )
    return found


def check_recipe(folder: Folder, recipe: Recipe) -> Kept:
    kept = _kept_song(recipe)
    found = _problems(folder, recipe, kept)
    if kept is not None and not found:
        return kept
    problems = "; ".join(problem for problem, _ in found)
    fixes = "; ".join(dict.fromkeys(fix for _, fix in found))
    raise UserError(f"{recipe.video.name} can't be applied: {problems}. Fix: {fixes}")


def _carried_settings(cut: Revision) -> dict[str, Any]:
    kept = cut.settings.model_dump(mode="json", by_alias=True)
    kept["song"]["delay"] = cut.settings.song.delay
    return {name: value for name, value in kept.items() if name not in BOUND_SETTINGS}


def _applied_settings(folder: Folder, carried: dict[str, Any]) -> list[str]:
    now = _without_what_build_writes(
        project_settings(folder).model_dump(mode="json", by_alias=True)
    )
    return [
        name
        for name, value in _without_what_build_writes(carried).items()
        if now.get(name) != value
    ]


def _without_what_build_writes(settings: dict[str, Any]) -> dict[str, Any]:
    song = {
        name: value
        for name, value in settings["song"].items()
        if name not in ("start", "delay")
    }
    kept = {name: value for name, value in settings.items() if name != "length"}
    return kept | {"song": song}


def _settings_differ(folder: Folder, carried: dict[str, Any]) -> bool:
    now = project_settings(folder).model_dump(mode="json", by_alias=True)
    now = _without_what_build_writes(now)
    return any(
        now.get(name) != value
        for name, value in _without_what_build_writes(carried).items()
    )


def _needs_song(folder: Folder, sha256: str) -> bool:
    path = song_path(folder)
    return not path.is_file() or "sha256:" + file_sha256(path) != sha256


def _step_states(
    found: pipeline.Status, needs_song: bool, dry_run: bool, unchanged: bool
) -> dict[str, str]:
    every = found.steps | found.project
    waiting = WOULD_RUN if dry_run else RAN
    states = {
        name: READY if every[name].status == "ready" else waiting for name in STEPS
    }
    if needs_song:
        states["song"] = waiting
    if not unchanged:
        states["assemble"] = states["draft"] = waiting
    return states


def _refuse_without_clips(folder: Folder) -> None:
    if not clips(folder):
        raise UserError(
            "There are no clips in the folder. Fix: add footage to the folder"
        )


def _refused_by_build(
    error: UserError, name: str, before: Revision | None
) -> UserError:
    problems = "; ".join(
        part.partition(" Fix:")[0].rstrip(". ") for part in str(error).split("; ")
    )
    undo = (
        f"pmag edit restore {before.revision} goes back to the cut before the recipe"
        if before
        else "there was no cut before the recipe"
    )
    return UserError(
        f"The recipe of {name} can't be laid on this footage: {problems}. "
        "The song, settings and cut of this folder were already changed to the recipe's; "
        f"{undo}. Fix: place the parts that build refused by hand with pmag build"
    )


def _laid_counts(placed: Placement, mix: Mix) -> Laid:
    return Laid(
        effects=len(placed.effects),
        sounds=len(placed.sounds),
        mix=mix != Mix(),
        transitions=len(placed.thens),
        moves=sum(len(each) for each in placed.moves.values()),
    )


def _before_the_recipe(folder: Folder, name: str) -> Revision | None:
    own = {apply_command(name), assemble_command(name)}
    head = last_revision(folder)
    chain = revisions(folder, head) if head else []
    return next((each for each in reversed(chain) if each.command not in own), None)


def _lay_on_new_cut(
    folder: Folder, recipe: Recipe, unchanged: bool, before: Revision | None
) -> Placement:
    fps = presets(folder).defaults.fps
    new = load_revision(folder)
    spans = edit.reel_spans(new, fps)
    parts = edit.reel_time_parts(recipe.cut(), fps)
    placed = lay(spans, parts, edit.reel_length(new), fps)
    if not unchanged:
        text = json.dumps(_with_placement(edit.show(folder), placed, parts.mix))
        command = apply_command(recipe.video.name)
        try:
            edit.build(folder, text, dry_run=False, command=command)
        except UserError as error:
            raise _refused_by_build(error, recipe.video.name, before) from None
    return placed


def _is_applied(folder: Folder, command: str) -> bool:
    head = last_revision(folder)
    return head is not None and head.command == command


def _place_song(here: Folder, needs_song: bool, kept: Kept) -> None:
    _refuse_without_clips(here)
    if needs_song:
        take_kept(here, kept.name)


def apply_recipe(folder: Folder, target: str, dry_run: bool) -> Applied:
    recipe = find_recipe(folder, target)
    kept = check_recipe(folder, recipe)
    cut = recipe.cut()
    name = recipe.video.name
    song = _song_input(recipe)
    carried = _carried_settings(cut)
    needs_song = _needs_song(folder, song.sha256 if song else "")
    found = pipeline.status(folder)
    applied = _is_applied(folder, apply_command(name)) and not _settings_differ(
        folder, carried
    )
    result = Applied(
        recipe=name,
        steps={},
        settings={
            "applied": _applied_settings(folder, carried),
            "kept_from_folder": list(bound_setting_values(cut)),
        },
        instructions=instructions_of(recipe),
        warnings=difference_lines(preset_differences(folder, recipe)),
    )
    if dry_run:
        unchanged = applied and found.steps["scan"].status == READY
        steps = _step_states(found, needs_song, True, unchanged)
        return result.model_copy(update={"steps": steps})

    require_agreed_story(folder)
    refuse_unread_change(folder)
    before = _before_the_recipe(folder, name)
    prepared = pipeline.prepare(
        folder, partial(_place_song, needs_song=needs_song, kept=kept)
    )
    unchanged = applied and not (prepared.scanned.new or prepared.scanned.missing)
    if not unchanged:
        assembling = assemble_command(name)
        pipeline.set_settings(folder, carried, assembling)
        if assemble_step(folder).status(needs={}).status != READY:
            assemble(folder, assembling)
    placed = _lay_on_new_cut(folder, recipe, unchanged, before)
    draft = render(folder, final=False)
    head = load_revision(folder)
    return result.model_copy(
        update={
            "steps": _step_states(found, needs_song, False, unchanged),
            "alternative": head.alternative,
            "revision": head.revision,
            "laid": _laid_counts(placed, cut.mix),
            "dropped": placed.dropped,
            "warnings": result.warnings + draft.warnings,
            "files": draft.files,
        }
    )
