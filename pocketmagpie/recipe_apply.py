import json
import re
from typing import Any, NamedTuple

from pydantic import Field

from pocketmagpie import edit, effects, moves, pipeline, transitions
from pocketmagpie.assemble import (
    Revision,
    assemble,
    assemble_step,
    last_revision,
    load_revision,
)
from pocketmagpie.effects import Use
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
    bound_setting_values,
    cell_change,
    difference_lines,
    find_recipe,
    inset_change,
    preset_differences,
)
from pocketmagpie.render import render
from pocketmagpie.song import song_path
from pocketmagpie.songs import Kept, find_kept_file, take_kept
from pocketmagpie.sound import Placed
from pocketmagpie.sound.levels import Mix
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import (
    Folder,
    Seconds,
    State,
    UserError,
    file_sha256,
)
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


class Placement(NamedTuple):
    effects: list[Use]
    sounds: list[Placed]
    mix: Mix
    thens: dict[int, Then]
    moves: dict[int, list[dict[str, Any]]]
    dropped: list[Dropped]


class Applied(State):
    recipe: str
    steps: dict[str, str]
    settings: dict[str, list[str]]
    alternative: str | None = None
    revision: int | None = None
    laid: dict[str, Any] | None = None
    dropped: list[Dropped] = Field(default_factory=list)
    instructions: list[Instruction]
    warnings: list[str]
    files: list[str] = Field(default_factory=list)


def _dropped(what: str, start: Seconds, end: Seconds | None, why: str) -> Dropped:
    return Dropped.model_validate({"what": what, "from": start, "to": end, "why": why})


def lay(
    spans: list[tuple[Seconds, Seconds]],
    parts: edit.ReelParts,
    new_length: Seconds,
    fps: float,
) -> Placement:
    end, old_end = round(new_length * fps), round(parts.length * fps)
    ends = f"the reel ends at {new_length:.1f} s"
    dropped: list[Dropped] = []
    kept_effects: list[Use] = []
    for number, use in enumerate(parts.effects, 1):
        what = f"effect {number} {use.effect}"
        if round(use.from_ * fps) >= end:
            dropped.append(_dropped(what, use.from_, use.to, ends))
        elif round(use.to * fps) == old_end:
            kept_effects.append(use.model_copy(update={"to": new_length}))
        elif round(use.to * fps) > end:
            dropped.append(_dropped(what, use.from_, use.to, ends))
        else:
            kept_effects.append(use)
    kept_sounds: list[Placed] = []
    for number, heard in enumerate(parts.sounds, 1):
        if round(heard.at * fps) >= end:
            what = f"sound {number} {heard.sound}"
            dropped.append(_dropped(what, heard.at, None, ends))
        else:
            kept_sounds.append(heard)
    frames = [(round(began * fps), round(until * fps)) for began, until in spans]
    cuts = {until: number for number, (_, until) in enumerate(frames[:-1])}
    thens: dict[int, Then] = {}
    for frame, then in parts.thens.items():
        if frame in cuts:
            thens[cuts[frame]] = then
        else:
            what = f"{then.transition} transition"
            why = "the new reel has no cut there"
            dropped.append(_dropped(what, round(frame / fps, 6), None, why))
    clips_by_span = {span: number for number, span in enumerate(frames)}
    laid_moves: dict[int, list[dict[str, Any]]] = {}
    for span, found in parts.moves.items():
        if span in clips_by_span:
            laid_moves[clips_by_span[span]] = found
            continue
        why = "no shot of the new reel has the same time"
        dropped += [
            _dropped(
                f"move {each['move']}",
                round(span[0] / fps, 6),
                round(span[1] / fps, 6),
                why,
            )
            for each in found
        ]
    return Placement(kept_effects, kept_sounds, parts.mix, thens, laid_moves, dropped)


def _with_placement(plan: dict[str, Any], placed: Placement) -> dict[str, Any]:
    shots = [dict(each) for each in plan["clips"]]
    for number, then in placed.thens.items():
        shots[number]["then"] = edit.printed_then(then)
    for number, found in placed.moves.items():
        shots[number]["moves"] = found
    return plan | {
        "clips": shots,
        "effects": [edit.printed_effect(use, use.to, None) for use in placed.effects],
        "sounds": [edit.printed_sound(use, None) for use in placed.sounds],
        "mix": edit.printed_mix(placed.mix, None),
    }


def _part_line(part: BoundPart) -> str:
    was = f"was {part.shot} {part.in_:g} to {part.out:g} s"
    if part.part == "clip":
        why = f", '{part.why or 'no reason given'}'"
        where = f"{part.reel_from:g} to {part.reel_to:g} s of the reel"
        return f"Re-pick clip {part.number} ({where}): {was}{why}."
    if part.part == "inset":
        where = f"{part.reel_from:g} to {part.reel_to:g} s of the reel"
        return f"Re-pick inset {part.number} ({where}): {was}."
    where = f"lands at {part.reel_from:g} s of the reel"
    return f"Re-pick collage cell {part.number} ({where}): {was}."


def instruction_line(each: Instruction) -> str:
    said = [_part_line(part) for part in each.original]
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
        Instruction(
            number=0,
            step=step.number,
            command=step.command,
            actor=step.actor,
            rule=step.rule or "",
            original=step.bound,
        )
        for step in recipe.steps
        if step.name == "edit" and not step.carries_over
    ]
    cut = recipe.cut()
    rules = " ".join(each.rule for each in found)
    for name, text in bound_setting_values(cut).items():
        if f"{name}:" not in rules:
            found.append(
                Instruction(
                    number=0,
                    step=None,
                    command=f"set {name}",
                    actor=None,
                    rule=f"{name}: {text}",
                    original=[],
                )
            )
    found += [
        Instruction(
            number=0,
            step=None,
            command="inset" if part.part == "inset" else "collage",
            actor=None,
            rule=rule,
            original=[part],
        )
        for rule, part in _unnamed_parts(recipe, cut)
    ]
    return [each.model_copy(update={"number": n}) for n, each in enumerate(found, 1)]


def _unknown_names(cut: Revision) -> tuple[list[str], list[str]]:
    code: list[str] = []
    heard: list[str] = []
    named = (
        [(use.effect, effects.find) for use in cut.effects]
        + [
            (use.move, moves.find)
            for uses in [*(c.moves for c in cut.clips), *(i.moves for i in cut.insets)]
            for use in uses
        ]
        + [(each.then.transition, transitions.find) for each in cut.clips]
    )
    for name, find in named:
        try:
            find(name)
        except UserError:
            code.append(name)
    for use in cut.sounds:
        try:
            sounds.check(use.sound)
        except UserError:
            heard.append(use.sound)
    return sorted(set(code)), sorted(set(heard))


def _song_input(recipe: Recipe) -> Input | None:
    return next((each for each in recipe.inputs if each.role == "song"), None)


def _kept_song(recipe: Recipe) -> Kept | None:
    made = _song_input(recipe)
    return find_kept_file(made.sha256, made.bytes) if made else None


def check_recipe(folder: Folder, recipe: Recipe) -> Kept:
    name = recipe.video.name
    problems: list[str] = []
    fixes: list[str] = []
    if recipe.version > RECIPE_VERSION:
        problems.append(
            f"it was made by a newer pmag (recipe version {recipe.version})"
        )
        fixes.append("update pmag")
    kept = _kept_song(recipe)
    if not kept:
        problems.append("its song is not in the song library")
        fixes.append("ask the user to run pmag songs add <file> with that song")
    code, heard = _unknown_names(recipe.cut())
    if code:
        problems.append(f"this pmag does not know {', '.join(code)}")
        fixes.append("update pmag")
    if heard:
        problems.append(f"the sounds {', '.join(heard)} are not in the sound library")
        fixes.append("ask the user to pmag sounds add them")
    try:
        check_formats(presets(folder), recipe.cut().settings.formats or [])
    except UserError as error:
        problems.append(str(error))
        fixes.append("ask the user to add the format to the presets (pmag set-folder)")
    if problems or not kept:
        raise UserError(
            f"{name} can't be applied: {'; '.join(problems)}. Fix: {'; '.join(dict.fromkeys(fixes))}"
        )
    return kept


def _carried_settings(cut: Revision) -> dict[str, Any]:
    kept = cut.settings.model_dump(mode="json", by_alias=True)
    return {name: value for name, value in kept.items() if name not in BOUND_SETTINGS}


def _applied_settings(folder: Folder, carried: dict[str, Any]) -> list[str]:
    now = project_settings(folder).model_dump(mode="json", by_alias=True)
    return [name for name, value in carried.items() if now.get(name) != value]


def _needs_song(folder: Folder, sha256: str) -> bool:
    path = song_path(folder)
    return not path.is_file() or "sha256:" + file_sha256(path) != sha256


def _step_states(folder: Folder, needs_song: bool, dry_run: bool) -> dict[str, str]:
    found = pipeline.status(folder)
    every = found.steps | found.project
    waiting = RAN if not dry_run else WOULD_RUN
    states = {
        name: READY if every[name].status == "ready" else waiting for name in STEPS
    }
    if needs_song:
        states["song"] = waiting
    return states


def _refuse_without_clips(folder: Folder) -> None:
    if not clips(folder):
        raise UserError(
            "There are no clips in the folder. Fix: add footage to the folder"
        )


def _refused_by_build(error: UserError, name: str) -> UserError:
    problems = re.sub(r"\.? ?Fix:[^;]*", "", str(error)).rstrip(". ")
    return UserError(
        f"The recipe of {name} can't be laid on this footage: {problems}. "
        "Fix: place the parts that build refused by hand with pmag build"
    )


def _laid_counts(placed: Placement) -> dict[str, Any]:
    return {
        "effects": len(placed.effects),
        "sounds": len(placed.sounds),
        "mix": placed.mix != Mix(),
        "transitions": len(placed.thens),
        "moves": sum(len(each) for each in placed.moves.values()),
    }


def _lay_on_new_cut(folder: Folder, recipe: Recipe, command: str) -> Placement:
    fps = presets(folder).defaults.fps
    spans = edit.reel_spans(load_revision(folder), fps)
    parts = edit.reel_time_parts(recipe.cut(), fps)
    placed = lay(spans, parts, spans[-1][1], fps)
    head = last_revision(folder)
    if not head or head.command != command:
        text = json.dumps(_with_placement(edit.show(folder), placed))
        try:
            edit.build(folder, text, False, command)
        except UserError as error:
            raise _refused_by_build(error, recipe.video.name) from None
    return placed


def apply_recipe(folder: Folder, target: str, dry_run: bool) -> Applied:
    recipe = find_recipe(folder, target, "ask the user to run pmag recipe apply <path>")
    kept = check_recipe(folder, recipe)
    cut = recipe.cut()
    song = _song_input(recipe)
    carried = _carried_settings(cut)
    settings = {
        "applied": _applied_settings(folder, carried),
        "kept_from_folder": list(bound_setting_values(cut)),
    }
    needs_song = _needs_song(folder, song.sha256 if song else "")
    result = Applied(
        recipe=recipe.video.name,
        steps=_step_states(folder, needs_song, dry_run),
        settings=settings,
        instructions=instructions_of(recipe),
        warnings=difference_lines(preset_differences(folder, recipe)),
    )
    if dry_run:
        return result

    def place_song(here: Folder) -> None:
        _refuse_without_clips(here)
        if needs_song:
            take_kept(here, kept.name)

    pipeline.prepare(folder, place_song)
    assembling = f"assemble --recipe {recipe.video.name}"
    pipeline.set_settings(folder, carried, assembling)
    if assemble_step(folder).status(needs={}).status != READY:
        assemble(folder, assembling)
    placed = _lay_on_new_cut(folder, recipe, f"recipe apply {recipe.video.name}")
    draft = render(folder, final=False)
    head = load_revision(folder)
    return result.model_copy(
        update={
            "alternative": head.alternative,
            "revision": head.revision,
            "laid": _laid_counts(placed),
            "dropped": placed.dropped,
            "warnings": result.warnings + draft.warnings,
            "files": draft.files,
        }
    )
