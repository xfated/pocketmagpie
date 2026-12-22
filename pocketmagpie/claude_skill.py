import os
from pathlib import Path
from typing import Literal

from pocketmagpie.state import UserError, refuse_devices, replace_file_below, tilde

NAME = "pmag-grade-folder"
TEXT = Path(__file__).with_suffix(".md")
# A skill file with both lines in its frontmatter is one that pmag wrote, so it may
# replace or delete it. Must match claude_skill.md, also the copies already installed.
OWN_LINES = {f"name: {NAME}", "metadata: {made-by: pmag}"}

Change = Literal["add", "update"]


def installed_skill() -> Path:
    # Claude Code keeps personal skills here, or under CLAUDE_CONFIG_DIR when it is set.
    home = os.environ.get("CLAUDE_CONFIG_DIR")
    return (
        (Path(home) if home else Path.home() / ".claude") / "skills" / NAME / "SKILL.md"
    )


def _made_by_pmag(content: bytes) -> bool:
    lines = content.decode(errors="replace").splitlines()
    if lines[:1] != ["---"] or "---" not in lines[1:]:
        return False
    return OWN_LINES <= set(lines[1 : lines.index("---", 1)])


def _not_ours(path: Path) -> UserError:
    return UserError(f"{tilde(path)} isn't pmag's. Fix: move it away.")


def _own_content(file: Path) -> bytes | None:
    """Refuses a link and anything a person made, so that neither is written or deleted."""
    folder = file.parent
    for path in (folder.parent.parent, folder.parent):
        if (path.exists() or path.is_symlink()) and not path.is_dir():
            raise UserError(
                f"{tilde(path)} isn't a folder that can be reached. Fix: move it away."
            )
    for path in (folder, file):
        if path.is_symlink():
            raise UserError(f"{tilde(path)} is a link. Fix: remove the link.")
    if folder.exists() and not folder.is_dir():
        raise _not_ours(folder)
    if not file.exists():
        if folder.is_dir() and any(folder.iterdir()):
            raise _not_ours(folder)
        return None
    refuse_devices(file)
    content = file.read_bytes()
    if not _made_by_pmag(content):
        raise _not_ours(file)
    return content


def _cant_change(file: Path, error: OSError) -> UserError:
    return UserError(
        f"Can't change {tilde(file)}: {error.strerror}. Fix: make its folders yours "
        "and writable, then try again."
    )


def add_skill(*, dry_run: bool = False) -> Change | None:
    file = installed_skill()
    try:
        before, wanted = _own_content(file), TEXT.read_bytes()
        if before == wanted:
            return None
        if not dry_run:
            replace_file_below(file, wanted, file.parent)
    except OSError as error:
        raise _cant_change(file, error) from None
    return "add" if before is None else "update"


def remove_skill(*, dry_run: bool = False) -> bool:
    file = installed_skill()
    try:
        if _own_content(file) is None:
            return False
        if not dry_run:
            file.unlink()
            if not any(file.parent.iterdir()):
                file.parent.rmdir()
    except OSError as error:
        raise _cant_change(file, error) from None
    return True
