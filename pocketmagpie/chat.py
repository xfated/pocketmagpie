import hashlib
import json
import os
import shutil
from pathlib import Path

from pocketmagpie.project import project_name
from pocketmagpie.state import Folder, UserError, actor, replace_file

KIT = Path(__file__).parents[1] / "editor"
SHEETS = "sheets"
INSTALLED = ".installed.json"
COMMAND = [
    "claude",
    "--setting-sources",
    "project",
    "--strict-mcp-config",
    "--tools",
    "Bash,Read,Skill,Agent",
]
TRUST_NOTE = (
    "Claude Code asks once whether to trust this folder. Every pmag command is "
    "refused until you say yes."
)


def installed_kit() -> Path:
    return Path.home() / ".pocketmagpie/editor"


def _files(folder: Path) -> dict[Path, bytes]:
    return {
        file.relative_to(folder): file.read_bytes()
        for file in sorted(folder.rglob("*"))
        if file.is_file() and "__pycache__" not in file.parts
    }


def _installed_before(target: Path) -> set[Path]:
    record = target / INSTALLED
    if not record.is_file():
        return set()
    named = {Path(name) for name in json.loads(record.read_text())}
    return {name for name in named if not name.is_absolute() and ".." not in name.parts}


def _refuse_a_linked_kit(target: Path) -> None:
    for place in (target, *target.rglob("*")):
        if place.is_symlink():
            raise UserError(f"{place} is a link. Fix: remove the link.")
    if (target / SHEETS).exists() and not (target / SHEETS).is_dir():
        raise UserError(f"{target / SHEETS} is not a folder. Fix: remove it.")


def install_kit(*, dry_run: bool = False) -> bool:
    target = installed_kit()
    if target.exists():
        _refuse_a_linked_kit(target)
    wanted = _files(KIT)
    before = _installed_before(target)
    stale = before - wanted.keys()
    changed = [
        name
        for name, content in wanted.items()
        if not (target / name).is_file() or (target / name).read_bytes() != content
    ]
    updated = bool(changed or stale)
    if dry_run:
        return updated
    for name in changed:
        replace_file(target / name, wanted[name])
    for name in stale:
        (target / name).unlink(missing_ok=True)
    names = sorted(str(name) for name in wanted)
    replace_file(target / INSTALLED, json.dumps(names).encode())
    (target / SHEETS).mkdir(exist_ok=True)
    return updated


def refuse_claude() -> None:
    if actor() == "claude":
        raise UserError(
            "Claude can't start another editor session. Fix: ask the user to run "
            "pmag chat in their own terminal."
        )


def start() -> None:
    if not shutil.which("claude"):
        raise UserError(
            "Claude Code isn't installed. Fix: install it from "
            "https://claude.com/claude-code"
        )
    print(TRUST_NOTE, flush=True)
    os.chdir(installed_kit())
    os.execvpe(COMMAND[0], COMMAND, os.environ | {"PMAG_ACTOR": "claude"})


def share_sheet(folder: Folder, sheet: Path) -> Path:
    """The editor session reads only its kit folder, so it gets a copy of the sheet."""
    if actor() != "claude":
        return sheet
    place = hashlib.sha256(str(folder.root).encode()).hexdigest()[:8]
    name = f"{project_name(folder)}-{place}-{sheet.name}"
    copy = installed_kit() / SHEETS / name
    replace_file(copy, sheet.read_bytes())
    return copy
