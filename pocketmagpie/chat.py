import os
import shutil
from pathlib import Path

from pocketmagpie.project import project_name
from pocketmagpie.state import Folder, UserError, actor, replace_file

KIT = Path(__file__).parents[1] / "editor"
SHEETS = "sheets"
COMMAND = [
    "claude",
    "--setting-sources",
    "project",
    "--strict-mcp-config",
    "--tools",
    "Bash,Read,Skill",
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
        if file.is_file()
        and "__pycache__" not in file.parts
        and file.relative_to(folder).parts[0] != SHEETS
    }


def install_kit(*, dry_run: bool = False) -> bool:
    """Whether the installed kit differed from the repo's. Only kit files are touched."""
    target = installed_kit()
    wanted = _files(KIT)
    present = _files(target) if target.is_dir() else {}
    updated = wanted != present
    if dry_run:
        return updated
    for name, content in wanted.items():
        if present.get(name) != content:
            replace_file(target / name, content)
    for name in present.keys() - wanted.keys():
        (target / name).unlink()
    (target / SHEETS).mkdir(parents=True, exist_ok=True)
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
    copy = installed_kit() / SHEETS / f"{project_name(folder)}-{sheet.name}"
    replace_file(copy, sheet.read_bytes())
    return copy
