import fcntl
import hashlib
import json
import os
import shutil
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError

from pocketmagpie import tools
from pocketmagpie.project import project_name
from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    actor,
    refuse_claude,
    replace_file,
)

KIT = Path(__file__).parents[1] / "editor"
SHEETS = "sheets"
INSTALLED = ".installed.json"
FIRST_MESSAGE = "Start: greet me in one line, then follow the Start routine of the pmag-driver skill."
# Claude Code 2.1.351 reads a prompt placed right after --tools as a tool name, so it follows "--".
COMMAND = [
    "claude",
    "--setting-sources",
    "project",
    "--strict-mcp-config",
    "--tools",
    "Bash,Read,Skill,Agent",
    "--",
    FIRST_MESSAGE,
]
TRUST_NOTE = (
    "Claude Code asks once whether to trust this folder. Every pmag command is "
    "refused until you say yes."
)
APP_START_SECONDS = 10
APP_POLL_SECONDS = 0.1
MAX_LOCK_BYTES = 1000
ALREADY_RUNNING = (
    "Claude is already running in another terminal. "
    "Fix: go back to it, or quit it first."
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


def _strays(target: Path, wanted: set[Path]) -> set[Path]:
    # A session can write under .claude/ or CLAUDE.md, and Claude Code loads skills, agents,
    # settings and instructions from there in the next session, so only kit files stay.
    found = {
        file.relative_to(target)
        for file in [target / "CLAUDE.md", *(target / ".claude").rglob("*")]
        if file.is_file()
    }
    return found - wanted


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
    stale = (before - wanted.keys()) | _strays(target, set(wanted))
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


def refuse_claude_session(action: str, command: str) -> None:
    refuse_claude(
        f"Claude can't {action}. Fix: ask the user to run {command} in their own terminal."
    )


def port_in_use(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        return False
    return True


def start_app(
    port: int, say: Callable[[str], None], quiet: bool = False
) -> tools.Detached | None:
    if port_in_use(port):
        say(f"The app may already be running at http://127.0.0.1:{port}.")
        return None
    return tools.Detached(
        [sys.executable, "-m", "pocketmagpie", "app", "--port", str(port)], quiet
    )


def wait_for_app(port: int) -> bool:
    for _ in range(round(APP_START_SECONDS / APP_POLL_SECONDS)):
        if port_in_use(port):
            return True
        time.sleep(APP_POLL_SECONDS)
    return False


class RunningChat(State):
    pid: int
    pane: str | None

    def summary(self) -> dict[str, object]:
        return self.model_dump(include={"pid", "pane"})


def _lock_path() -> Path:
    return Path.home() / ".pocketmagpie/chat.json"


def running_chat() -> RunningChat | None:
    try:
        fd = os.open(_lock_path(), os.O_RDONLY)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return _written_by_holder(fd)
        return None
    finally:
        os.close(fd)


def _written_by_holder(fd: int) -> RunningChat:
    try:
        return RunningChat.model_validate_json(os.pread(fd, MAX_LOCK_BYTES, 0))
    except ValidationError:
        return RunningChat(pid=0, pane=None)


def _lock_for_this_chat() -> int:
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        mine = RunningChat(pid=os.getpid(), pane=os.environ.get("TMUX_PANE"))
        os.ftruncate(fd, 0)
        os.pwrite(fd, mine.model_dump_json().encode(), 0)
    except OSError as error:
        os.close(fd)
        if isinstance(error, BlockingIOError):
            raise UserError(ALREADY_RUNNING) from None
        raise
    return fd


def start(port: int) -> int:
    if not shutil.which("claude"):
        raise UserError(
            "Claude Code isn't installed. Fix: install it from "
            "https://claude.com/claude-code"
        )
    lock = _lock_for_this_chat()
    app = None
    try:
        print(TRUST_NOTE, flush=True)
        app = start_app(port, lambda message: print(message, flush=True), quiet=True)
        if wait_for_app(port):
            print(f"PocketMagpie is at http://127.0.0.1:{port}", flush=True)
        else:
            print(
                "The app didn't start. Fix: run pmag app in another terminal.",
                flush=True,
            )
        env = dict(os.environ) | {"PMAG_ACTOR": "claude"}
        return tools.run_attached(COMMAND, installed_kit(), env)
    finally:
        if app:
            app.stop()
        os.close(lock)


def share_sheet(folder: Folder, sheet: Path) -> Path:
    """The editor session reads only its kit folder, so it gets a copy of the sheet."""
    if actor() != "claude":
        return sheet
    place = hashlib.sha256(str(folder.root).encode()).hexdigest()[:8]
    name = f"{project_name(folder)}-{place}-{sheet.name}"
    copy = installed_kit() / SHEETS / name
    replace_file(copy, sheet.read_bytes())
    return copy
