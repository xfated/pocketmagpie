import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pocketmagpie.project import PROJECT
from pocketmagpie.scan import library
from pocketmagpie.state import (
    Folder,
    Stamp,
    UserError,
    locked,
    refuse_devices,
    refuse_links,
)

OLD_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
NEVER = datetime.min.replace(tzinfo=UTC)


def _old_outings(folder: Folder) -> list[dict[str, Any]]:
    path = folder.state / "outings.json"
    refuse_devices(path)
    try:
        listed: list[dict[str, Any]] = json.loads(path.read_bytes())["outings"]
        for outing in listed:
            if not OLD_ID.fullmatch(outing["id"]):
                raise ValueError(outing["id"])
            for entry in outing["files"]:
                if not isinstance(entry["id"], str):
                    raise TypeError(entry["id"])
        return listed
    except (OSError, ValueError, KeyError, TypeError):
        raise UserError(
            f"{path} can't be read. Fix: move it away to start the project again."
        ) from None


def _present(folder: Folder) -> list[dict[str, Any]]:
    return [
        outing
        for outing in _old_outings(folder)
        if (folder.state / "outings" / outing["id"]).is_dir()
    ]


def old_outing_warnings(folder: Folder) -> list[str]:
    if not (folder.state / "outings.json").exists():
        return []
    try:
        left = len(_present(folder)) - 1
    except UserError:
        return []
    if left < 1:
        return []
    message = (
        f"{left} older outings were not carried over to the project. They are still "
        "in .pocketmagpie/outings, and are never changed. Fix: move that folder and "
        "outings.json away to stop this message"
    )
    return [message]


def carry_over_old_outing(folder: Folder) -> None:
    state = folder.state
    if (state / PROJECT).exists() or not (state / "outings.json").exists():
        return
    with locked(state / "stamps/project.lock"):
        if (state / PROJECT).exists():
            return
        present = _present(folder)
        if present:
            taken = {f.id: f.taken for f in library(folder).files if f.taken}

            def newest(outing: dict[str, Any]) -> datetime:
                times = (taken.get(entry["id"], NEVER) for entry in outing["files"])
                return max(times, default=NEVER)

            source = state / "outings" / max(reversed(present), key=newest)["id"]
            _refuse_linked(source)
            _copy_state(source, state / PROJECT)
        else:
            (state / PROJECT).mkdir()


def _refuse_linked(source: Path) -> None:
    refuse_links(source)
    if source.is_symlink():
        raise UserError(f"{source} is a link. Fix: remove the link.")


def _copy_state(source: Path, target: Path) -> None:
    staged = target.with_name(f"{target.name}.copying")
    shutil.rmtree(staged, ignore_errors=True)
    try:
        shutil.copytree(
            source,
            staged,
            ignore=lambda folder, names: [
                name for name in names if (Path(folder) / name).is_symlink()
            ],
        )
        if (staged / "outing.json").exists():
            (staged / "outing.json").rename(staged / "project.json")
        _drop_outing_level_from_outputs(staged)
        staged.rename(target)
    except OSError:
        raise UserError(
            f"The old outing {source} can't be copied. Fix: free up space or fix its "
            "permissions, then run the command again."
        ) from None
    finally:
        shutil.rmtree(staged, ignore_errors=True)


def _drop_outing_level_from_outputs(staged: Path) -> None:
    for path in (staged / "stamps").glob("*.json"):
        try:
            stamp = Stamp.load(path)
        except UserError:
            path.unlink()
            continue
        stamp.outputs = [
            name.removeprefix("../") if name.startswith("../../") else name
            for name in stamp.outputs
        ]
        stamp.save(path)
