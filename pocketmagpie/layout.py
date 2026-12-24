import json
import os
from collections.abc import Iterator
from contextlib import suppress
from fcntl import LOCK_EX
from pathlib import Path
from typing import Any

from pocketmagpie.state import (
    ANALYSIS_CACHES,
    FIRST_WORKFLOW,
    FIRST_WORKFLOW_NAME,
    OLDER_LAYOUT,
    Busy,
    Stamp,
    State,
    UserError,
    Workflow,
    WorkflowId,
    Workflows,
    is_locked,
    locked,
    workflow_named_in,
    write_atomically,
)

FIRST_ARTIFACTS = f"workflows/{FIRST_WORKFLOW}/artifacts"
SET_ASIDE = "older-pmag"
STILL_WORKING = (
    "This folder must be moved to the new layout, and an older PocketMagpie is still "
    "working on it. Fix: wait until it is done or close it, then try again"
)


class Tracks(State):
    current: WorkflowId = FIRST_WORKFLOW
    claude: WorkflowId | None = None
    tracks: list[Workflow]

    def as_workflows(self) -> Workflows:
        for each in self.tracks:
            if each.name == "First track":
                each.name = FIRST_WORKFLOW_NAME
        return Workflows(
            current=self.current, claude=self.claude, workflows=self.tracks
        )


def new_name(name: str, known: set[str]) -> str:
    match name.split("/"):
        case ["library.json" | "tags.json"] | ["proxies", _, *_]:
            return f"analysis/{name}"
        case ["stamps", "scan.json"]:
            return f"analysis/{name}"
        case ["project", "shots.json"]:
            return "analysis/shots.json"
        case ["project", "stamps", "proxies.json" | "analyse.json" as stamp]:
            return f"analysis/stamps/{stamp}"
        case ["cache", kind, _, *_] if kind in ANALYSIS_CACHES:
            return f"analysis/{name.removeprefix('cache/')}"
        case ["renders", *_, video]:
            place = f"workflows/{workflow_named_in(video, known)}/output"
            return f"{place}/{name.removeprefix('renders/')}"
        case ["brief.json" | "picks.json" | "talk.json"]:
            return f"{FIRST_ARTIFACTS}/{name}"
        case ["project", _, *_]:
            return f"{FIRST_ARTIFACTS}/{name.removeprefix('project/')}"
        case ["tracks", workflow, "project", _, *_]:
            rest = name.removeprefix(f"tracks/{workflow}/project/")
            return f"workflows/{workflow}/artifacts/{rest}"
        case ["tracks", workflow, _, *_]:
            rest = name.removeprefix(f"tracks/{workflow}/")
            return f"workflows/{workflow}/artifacts/{rest}"
        case ["tracks.json"]:
            return "workflows.json"
    return name


def bring_over(state: Path) -> None:
    with locked(state / "stamps/layout.lock"):
        if OLDER_LAYOUT.isdisjoint(os.listdir(state)):
            return
        _refuse_work_in_progress(state)
        known = _known_tracks(state)
        _point_recipes_at_new_names(state, known)
        # The names that show an older layout go last, so a move that was cut off goes on.
        for name in sorted(_old_names(state, known), key=_shows_an_older_layout):
            _move(state, name, known)
        _remove_empty_folders(state)


def _shows_an_older_layout(name: str) -> bool:
    return name.partition("/")[0] in OLDER_LAYOUT


def _refuse_work_in_progress(state: Path) -> None:
    locks = set(state.rglob("*.lock")) - {state / "stamps/layout.lock"}
    if any(is_locked(lock, LOCK_EX) for lock in locks):
        raise Busy(STILL_WORKING)


def _known_tracks(state: Path) -> set[str]:
    saved = state / "tracks.json"
    if saved.exists():
        return {track.id for track in Tracks.load(saved).tracks}
    moved = state / "workflows.json"
    if moved.exists():
        return {workflow.id for workflow in Workflows.load(moved).workflows}
    return {FIRST_WORKFLOW}


def _old_names(state: Path, known: set[str]) -> Iterator[str]:
    for top in (*OLDER_LAYOUT, "stamps", "cache"):
        place = state / top
        if place.is_symlink():
            raise UserError(f"{place} is a link. Fix: remove the link.")
        inside = (path for path in place.rglob("*") if _is_kept(path))
        for path in [place] if place.is_file() else inside:
            name = path.relative_to(state).as_posix()
            if top in OLDER_LAYOUT or new_name(name, known) != name:
                yield name


def _is_kept(path: Path) -> bool:
    return path.is_symlink() or not path.is_dir()


def _move(state: Path, name: str, known: set[str]) -> None:
    old, new = state / name, state / new_name(name, known)
    content = _rewritten(state, name, known)
    if content is not None and (not new.exists() or new.read_bytes() == content):
        _write(new, content)
        old.unlink()
    elif os.path.lexists(new):
        aside = state / SET_ASIDE / name
        aside.parent.mkdir(parents=True, exist_ok=True)
        old.replace(aside)
    else:
        new.parent.mkdir(parents=True, exist_ok=True)
        old.rename(new)


def _rewritten(state: Path, name: str, known: set[str]) -> bytes | None:
    old = state / name
    if name == "tracks.json":
        return Tracks.load(old).as_workflows().file_bytes()
    if old.parent.name == "stamps" and old.suffix == ".json":
        with suppress(UserError):
            stamp = Stamp.load(old)
            made_in = old.parent.parent
            made_in_now = (state / new_name(name, known)).parent.parent
            stamp.outputs = [
                os.path.relpath(_moved(state, made_in / output, known), made_in_now)
                for output in stamp.outputs
            ]
            return stamp.file_bytes()
    return None


def _moved(state: Path, path: Path, known: set[str]) -> Path:
    name = os.path.relpath(os.path.normpath(path), state)
    return Path(os.path.normpath(state / new_name(name, known)))


def _point_recipes_at_new_names(state: Path, known: set[str]) -> None:
    prefix = ".pocketmagpie/"

    def renamed(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: renamed(each) for key, each in value.items()}
        if isinstance(value, list):
            return [renamed(each) for each in value]
        if isinstance(value, str) and value.startswith(prefix):
            return prefix + new_name(value.removeprefix(prefix), known)
        return value

    for path in (state / "recipes").glob("*.json"):
        with suppress(ValueError):
            recipe = json.loads(path.read_bytes())
            if (now := renamed(recipe)) != recipe:
                content = json.dumps(now, indent=2, ensure_ascii=False).encode() + b"\n"
                _write(path, content)


def _write(path: Path, content: bytes) -> None:
    write_atomically(path, lambda file: file.write(content))


def _remove_empty_folders(state: Path) -> None:
    tops = [*OLDER_LAYOUT, *(f"cache/{name}" for name in ANALYSIS_CACHES)]
    for top in tops:
        for folder, _, _ in (state / top).walk(top_down=False):
            with suppress(OSError):
                folder.rmdir()
