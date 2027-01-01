import os
import shutil
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any

from pocketmagpie.assemble import HISTORY, Revision, last_revision
from pocketmagpie.cards import next_draft, waiting_changes
from pocketmagpie.hard_moves import HARD_MOVES
from pocketmagpie.notes import brief, checked_text
from pocketmagpie.project import slug
from pocketmagpie.render import WITH_BARS, Made, rendered
from pocketmagpie.song import load_source, song_path
from pocketmagpie.state import (
    FIRST_WORKFLOW,
    FIRST_WORKFLOW_NAME,
    SCRATCH_PREFIXES,
    Folder,
    Forgiving,
    UserError,
    Workflow,
    Workflows,
    actor,
    add_own_file,
    changed_workflows,
    locked,
    on_workflow,
    refuse_links,
    saved_workflows,
    workflows_path,
)

NAME_LENGTH = 40
ID_LENGTH = 30
COPIED_FILES = (
    "brief.json",
    "picks.json",
    "project.json",
    "beats.json",
    "waveform.json",
    "captions.json",
    HISTORY,
    HARD_MOVES,
    "stamps/song.json",
    "stamps/assemble.json",
)
COPIED_FOLDERS = ("audio", "plans", "pitches", "edits")
FACTS = (
    "clips",
    "drafts",
    "song",
    "reference",
    "revision",
    "about",
    "latest",
    "draft_number",
    "changes",
)


def _short(workflow: Workflow) -> dict[str, str]:
    return {"id": workflow.id, "name": workflow.name}


def _read[T](fact: Callable[[], T]) -> T | None:
    try:
        return fact()
    except (UserError, OSError, ValueError):
        return None


def _facts(root: Path, workflow_id: str) -> dict[str, Any]:
    folder = _read(lambda: Folder(root, workflow_id))
    if folder is None:
        return dict.fromkeys(FACTS)
    cut = _read(lambda: last_revision(folder))
    source = _read(lambda: load_source(folder) if song_path(folder).exists() else None)
    wishes = _read(lambda: brief(folder))
    videos = _read(lambda: list(rendered(folder, None).values()))
    drafts = None if videos is None else [each for each in videos if not each.final]
    own = [each for each in videos or [] if not each.format.endswith(WITH_BARS)]
    return {
        "clips": cut and len(cut.clips),
        "drafts": None if drafts is None else len(drafts),
        "song": source and source.kept,
        "reference": wishes and (wishes.reference or None),
        "revision": cut and cut.revision,
        "about": wishes and (wishes.mood or wishes.occasion or None),
        "latest": _newest_kind(own) if own else None,
        "draft_number": _read(lambda: next_draft(folder, drafts) - 1)
        if drafts
        else None,
        "changes": _read(lambda: _changes_waiting(folder, cut))
        if own and own[0].final
        else None,
    }


def _changes_waiting(folder: Folder, cut: Revision | None) -> int:
    return sum(waiting_changes(folder, cut, Forgiving()).values())


def _newest_kind(videos: list[Made]) -> str:
    return "final" if videos[0].final else "draft"


def listing(root: Path) -> dict[str, Any]:
    kept = saved_workflows(Folder(root).root)
    mine = {}
    if actor() == "claude":
        yours = _read(lambda: on_workflow(root).workflow)
        mine = {
            workflow.id: {"yours": workflow.id == yours} for workflow in kept.open()
        }
    return {
        "workflows": [
            {
                **_short(workflow),
                "made": workflow.made and workflow.made.isoformat(),
                "current": workflow.id == kept.current,
                **mine.get(workflow.id, {}),
                **_facts(root, workflow.id),
            }
            for workflow in kept.open()
        ],
        "removed": [
            _short(workflow) for workflow in kept.workflows if workflow.removed
        ],
    }


def header(folder: Folder) -> dict[str, Any]:
    kept = saved_workflows(folder.root)
    return _short(kept.named(folder.workflow)) | {"count": len(kept.open())}


def shown_workflows(folder: Folder) -> dict[str, Any]:
    kept = saved_workflows(folder.root)
    if len(kept.open()) < 2:
        return {"workflow": None}
    shown = {"workflow": _short(kept.named(folder.workflow))}
    if actor() == "claude" and folder.workflow != kept.current:
        shown["user_workflow"] = _short(kept.named(kept.current))
    return shown


def folder_line_end(folder: Folder) -> str:
    shown = shown_workflows(folder)
    if not shown["workflow"]:
        return ""
    looking = shown.get("user_workflow")
    elsewhere = f"; the user is looking at {looking['name']}" if looking else ""
    return f" (workflow: {shown['workflow']['name']}{elsewhere})"


def _found(candidates: Iterable[Workflow], asked: str) -> Workflow:
    candidates = list(candidates)
    wanted = asked.strip().casefold()
    by_id = [workflow for workflow in candidates if workflow.id == asked]
    by_name = [
        workflow for workflow in candidates if workflow.name.casefold() == wanted
    ]
    as_shown = [workflow for workflow in by_name if workflow.name == asked]
    if len(as_shown) == 1:
        return as_shown[0]
    if by_id and by_name and by_id[0] not in by_name:
        raise UserError(
            f"{asked} is the name of one workflow and the id of another. "
            "Fix: write the name as pmag workflow shows it"
        )
    named = by_id or by_name
    if len(named) > 1:
        raise UserError(
            "More than one workflow had that name. Fix: give its id, from pmag workflow"
        )
    if not named:
        raise UserError("There is no such video. Fix: pmag workflow")
    return named[0]


def checked_workflow_name(name: str) -> str:
    return checked_text(name, NAME_LENGTH, "A video name", minimum=1)


def _words_taken(others: list[Workflow]) -> set[str]:
    return {word for each in others for word in (each.name.casefold(), each.id)}


def _checked_name(kept: Workflows, name: str, renamed: str | None = None) -> str:
    name = checked_workflow_name(name)
    others = [workflow for workflow in kept.open() if workflow.id != renamed]
    # inPageWords in app/workflows.js: change both together.
    if name.casefold() in _words_taken(others):
        raise UserError("Another video has that name already. Fix: choose another name")
    return name


def _free_name(kept: Workflows, name: str) -> str:
    taken = _words_taken(kept.open())
    found, number = name, 1
    while found.casefold() in taken:
        number += 1
        ending = f" ({number})"
        found = name[: NAME_LENGTH - len(ending)] + ending
    return found


def _new_id(folder: Folder, kept: Workflows, name: str) -> str:
    base = slug(name, ID_LENGTH, "workflow")
    if f"{base}-".startswith(SCRATCH_PREFIXES):
        base = slug(f"workflow {name}", ID_LENGTH, "workflow")
    known = {workflow.id for workflow in kept.workflows}
    known |= {workflow.name.casefold() for workflow in kept.open()}
    found, number = base, 1
    while found in known or os.path.lexists(folder.state / "workflows" / found):
        number += 1
        found = f"{base}-{number}"
    return found


def _open_workflow(kept: Workflows, workflow_id: str, chat_running: bool) -> None:
    if actor() == "claude":
        if not os.environ.get("PMAG_WORKFLOW"):
            kept.claude = workflow_id
    elif not chat_running:
        kept.claude = None
    elif workflow_id != kept.current:
        kept.claude = kept.claude_is_on()
    kept.current = workflow_id


def _who_stays_behind(kept: Workflows) -> str | None:
    if asked := os.environ.get("PMAG_WORKFLOW"):
        if asked == kept.current:
            return None
        return (
            "This conversation stays on its workflow. The user carries on in the page."
        )
    claudes = kept.named(kept.claude_is_on())
    if actor() == "claude" or claudes.id == kept.current or claudes.removed:
        return None
    return f"Claude carries on in {claudes.name}."


def _answer(
    kept: Workflows, workflow: Workflow, note: str | None = None
) -> dict[str, Any]:
    return {
        "workflow": _short(workflow),
        "current": _short(kept.named(kept.current)),
        "note": note,
    }


def _files_to_copy(source: Folder) -> list[Path]:
    found = [source.artifacts / name for name in COPIED_FILES]
    for name in COPIED_FOLDERS:
        place = source.artifacts / name
        if not place.is_symlink():
            found += sorted(place.rglob("*"))
    return [
        path
        for path in found
        if path.is_file() and not path.is_symlink() and not path.name.startswith(".")
    ]


def _copy_workflow(source: Folder, target: Folder) -> None:
    with locked(source.artifacts / "stamps/edit.lock"):
        for path in _files_to_copy(source):
            refuse_links(path)
            add_own_file(path, target.artifacts / path.relative_to(source.artifacts))


def _make_copy(source: Folder, workflow_id: str) -> None:
    target = Folder(source.root, workflow_id)
    target.artifacts.mkdir(parents=True)
    try:
        _copy_workflow(source, target)
    except BaseException:
        shutil.rmtree(target.artifacts.parent, ignore_errors=True)
        raise


def new_workflow(
    root: Path, name: str, *, copy: bool, chat_running: bool, stay: bool = False
) -> dict[str, Any]:
    folder = Folder(root)
    source = on_workflow(root) if copy else None
    with changed_workflows(folder.root) as kept:
        name = _checked_name(kept, name)
        made = Workflow(
            id=_new_id(folder, kept, name),
            name=name,
            made=datetime.now().astimezone(),
        )
        if source:
            _make_copy(source, made.id)
        kept.workflows.append(made)
        if not stay:
            _open_workflow(kept, made.id, chat_running)
    return _answer(kept, made, None if stay else _who_stays_behind(kept))


def switch_workflow(root: Path, asked: str, *, chat_running: bool) -> dict[str, Any]:
    with changed_workflows(Folder(root).root) as kept:
        workflow = _found(kept.open(), asked)
        _open_workflow(kept, workflow.id, chat_running)
    return _answer(kept, workflow, _who_stays_behind(kept))


def rename_workflow(root: Path, asked: str, name: str) -> dict[str, Any]:
    with changed_workflows(Folder(root).root) as kept:
        workflow = _found(kept.open(), asked)
        workflow.name = _checked_name(kept, name, renamed=workflow.id)
    return _answer(kept, workflow)


def remove_workflow(root: Path, asked: str, *, chat_running: bool) -> dict[str, Any]:
    with changed_workflows(Folder(root).root) as kept:
        workflow = _found(kept.open(), asked)
        if len(kept.open()) == 1:
            raise UserError("The last workflow stays. Fix: make another one first")
        user_took_it_from_claude = actor() != "claude" and chat_running
        if kept.claude_is_on() == workflow.id:
            kept.claude = workflow.id if user_took_it_from_claude else None
        workflow.removed = datetime.now().astimezone()
        if kept.current == workflow.id:
            kept.current = kept.open_ids()[-1]
    return _answer(kept, workflow)


def restore_workflow(root: Path, asked: str, name: str | None) -> dict[str, Any]:
    with changed_workflows(Folder(root).root) as kept:
        workflow = _found((each for each in kept.workflows if each.removed), asked)
        if workflow.id in {each.name.casefold() for each in kept.open()}:
            raise UserError(
                "Another workflow is called by this one's id. Fix: rename that one first"
            )
        try:
            workflow.name = _checked_name(
                kept, name or workflow.name, renamed=workflow.id
            )
        except UserError as error:
            if name:
                raise
            raise UserError(
                "Another workflow has that name now. Fix: pmag workflow restore <id> "
                "--as <name>"
            ) from error
        workflow.removed = None
    return _answer(kept, workflow)


def holds_work(folder: Folder) -> bool:
    if workflows_path(folder.root).exists():
        return True
    return any(
        (folder.artifacts / name).exists() for name in COPIED_FILES + COPIED_FOLDERS
    )


def adds_workflows(root: Path, theirs: Workflows) -> bool:
    if _workflows_only_in(theirs, saved_workflows(root)):
        return True
    first_renamed = theirs.named(FIRST_WORKFLOW).name != FIRST_WORKFLOW_NAME
    return first_renamed and not workflows_path(root).exists()


def _workflows_only_in(theirs: Workflows, mine: Workflows) -> list[Workflow]:
    known = {workflow.id for workflow in mine.workflows}
    return [workflow for workflow in theirs.workflows if workflow.id not in known]


def add_workflows(root: Path, theirs: Workflows) -> None:
    list_lost = not workflows_path(root).exists()
    with changed_workflows(root) as kept:
        if list_lost and FIRST_WORKFLOW in theirs.open_ids():
            kept.named(FIRST_WORKFLOW).name = theirs.named(FIRST_WORKFLOW).name
        for workflow in _workflows_only_in(theirs, kept):
            workflow.name = _free_name(kept, workflow.name)
            kept.workflows.append(workflow)
