import fcntl
import hashlib
import http.client
import json
import os
import shutil
import socket
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from pydantic import AwareDatetime, ValidationError

from pocketmagpie import tools
from pocketmagpie.project import project_name
from pocketmagpie.state import (
    SIGNAL_EXIT_CODES,
    Folder,
    State,
    UserError,
    actor,
    refuse_claude,
    replace_file,
    tilde,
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
CLAUDE_MISSING = (
    "Claude Code isn't installed. Fix: install it from https://claude.com/claude-code"
)
NO_FOLDER = (
    "No folder is open. Fix: pmag open <path>, or choose one in the app with pmag app, "
    "then run pmag chat again."
)
TRUST_NOTE = (
    "Claude Code asks once whether to trust this folder. Every pmag command is "
    "refused until you say yes."
)
APP_START_SECONDS = 2 * tools.BROWSER_OPEN_SECONDS + 5
APP_POLL_SECONDS = 0.1
APP_TITLE = b"<title>PocketMagpie</title>"
MAX_PAGE_BYTES = 4096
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


def _loaded_by_claude_code(name: Path) -> bool:
    # Claude Code loads skills, agents, settings, MCP servers and instructions from these
    # at any depth in the next session, and a Mac's disk ignores case in their names.
    parts = [part.casefold() for part in name.parts]
    file = parts[-1]
    return (
        ".claude" in parts
        or file == ".mcp.json"
        or (file.startswith("claude") and file.endswith(".md"))
    )


def _strays(target: Path, wanted: set[Path]) -> set[Path]:
    found = {file.relative_to(target) for file in target.rglob("*") if file.is_file()}
    return {name for name in found if _loaded_by_claude_code(name)} - wanted


def _changed(target: Path, wanted: dict[Path, bytes]) -> list[Path]:
    return [
        name
        for name, content in wanted.items()
        if not (target / name).is_file() or (target / name).read_bytes() != content
    ]


def _refuse_a_linked_kit(target: Path) -> None:
    for place in (target, *target.rglob("*")):
        if place.is_symlink():
            raise UserError(f"{place} is a link. Fix: remove the link.")
    if (target / SHEETS).exists() and not (target / SHEETS).is_dir():
        raise UserError(f"{target / SHEETS} is not a folder. Fix: remove it.")


class Installed(NamedTuple):
    updated: bool
    yours_removed: list[Path]


def _not_writable() -> UserError:
    home = tilde(installed_kit().parent)
    return UserError(
        f"Can't write to {home}: permission denied. Fix: make it yours with "
        f"sudo chown -R $USER {home}, then run pmag chat again."
    )


def install_kit(*, dry_run: bool = False) -> Installed:
    try:
        return _install_kit(dry_run)
    except PermissionError:
        raise _not_writable() from None


def _install_kit(dry_run: bool) -> Installed:
    target = installed_kit()
    if target.exists():
        _refuse_a_linked_kit(target)
    wanted = _files(KIT)
    before = _installed_before(target)
    strays = _strays(target, set(wanted))
    stale = (before - wanted.keys()) | strays
    yours = sorted(strays - before)
    if dry_run:
        return Installed(bool(stale or _changed(target, wanted)), yours)
    for name in stale:
        (target / name).unlink(missing_ok=True)
    changed = _changed(target, wanted)
    for name in changed:
        replace_file(target / name, wanted[name])
    names = sorted(str(name) for name in wanted)
    replace_file(target / INSTALLED, json.dumps(names).encode())
    (target / SHEETS).mkdir(exist_ok=True)
    return Installed(bool(stale or changed), yours)


def removed_note(names: list[Path]) -> str | None:
    if not names:
        return None
    listed = ", ".join(map(str, names))
    return f"Removed {listed} from the editor kit. Fix: keep your own files elsewhere."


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


def is_pocketmagpie(port: int) -> bool:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("GET", "/")
        return APP_TITLE in connection.getresponse().read(MAX_PAGE_BYTES)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def _port_taken(port: int, again: str) -> str:
    if is_pocketmagpie(port):
        return f"The app may already be running at http://127.0.0.1:{port}."
    return (
        f"Something is already using port {port}, so the app didn't start. Fix: if it "
        f"isn't PocketMagpie, quit and run {again} --port <number>."
    )


def _app_start_file() -> Path:
    return Path.home() / ".pocketmagpie/app-start.json"


def app_log_file() -> Path:
    return Path.home() / ".pocketmagpie/app.log"


def start_app(
    port: int, say: Callable[[str], None], again: str = "pmag chat"
) -> tools.Detached | None:
    if port_in_use(port):
        say(_port_taken(port, again))
        return None
    return tools.Detached(
        [sys.executable, "-m", "pocketmagpie", "app", "--json", "--port", str(port)],
        output=_app_start_file(),
        errors=app_log_file(),
    )


def no_browser_note(url: str) -> str:
    return (
        f"Couldn't open a browser. Open {url} yourself to watch. "
        "To comment or approve, start the app again once Chrome can open."
    )


class AppLine(State):
    url: str
    opened: bool = False


def _app_line() -> AppLine | None:
    try:
        return AppLine.model_validate_json(
            _app_start_file().read_text().splitlines()[0]
        )
    except (OSError, IndexError, ValueError):
        return None


def wait_for_app(app: tools.Detached) -> AppLine | None:
    for _ in range(round(APP_START_SECONDS / APP_POLL_SECONDS)):
        answer = _app_line()
        if answer:
            return answer
        if not app.running():
            return _app_line()
        time.sleep(APP_POLL_SECONDS)
    return None


def _say_where_the_app_is(app: tools.Detached) -> None:
    answer = wait_for_app(app)
    if not answer:
        print(
            f"The app didn't start. Fix: see {tilde(app_log_file())}, "
            "or run pmag app in another terminal.",
            flush=True,
        )
        return
    print(f"PocketMagpie is at {answer.url}", flush=True)
    if not answer.opened:
        print(no_browser_note(answer.url), flush=True)


class RunningChat(State):
    pid: int
    pane: str | None
    started: AwareDatetime | None = None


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


def _pane() -> str | None:
    env = os.environ
    return env.get("TMUX_PANE") if env.get("TMUX") else None


@contextmanager
def chat_lock() -> Iterator[None]:
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UserError(ALREADY_RUNNING) from None
        mine = RunningChat(
            pid=os.getpid(), pane=_pane(), started=datetime.now().astimezone()
        )
        os.ftruncate(fd, 0)
        os.pwrite(fd, mine.model_dump_json().encode(), 0)
        yield
    finally:
        os.close(fd)


def session_env() -> dict[str, str]:
    return dict(os.environ) | {"PMAG_ACTOR": "claude"}


def failed(code: int) -> bool:
    return bool(code) and code not in SIGNAL_EXIT_CODES


def claude_failed(code: int, then: str) -> str:
    return (
        f"Claude failed with code {code}. Its last lines are above. Fix: if it says "
        f"you're not signed in, run claude once to sign in, then {then}."
    )


def wait_for_enter(message: str, code: int) -> None:
    if not sys.stdin.isatty():
        return
    print(message, flush=True)
    with tools.exiting_on_hangup(code), suppress(KeyboardInterrupt, EOFError):
        sys.stdin.readline()


def start(port: int) -> int:
    if not shutil.which("claude"):
        raise UserError(CLAUDE_MISSING)
    with chat_lock():
        app = None
        try:
            print(TRUST_NOTE, flush=True)
            app = start_app(port, lambda message: print(message, flush=True))
            if app:
                _say_where_the_app_is(app)
            code = tools.run_attached(COMMAND, installed_kit(), session_env())
        finally:
            if app:
                app.stop()
    if failed(code) and os.environ.get("TMUX"):
        wait_for_enter(f"{claude_failed(code, '/ai')} Press Enter to close.", code)
    return code


def sheet_prefix(folder: Folder) -> str:
    place = hashlib.sha256(str(folder.root).encode()).hexdigest()[:8]
    return f"{project_name(folder)}-{place}-"


def share_sheet(folder: Folder, sheet: Path) -> Path:
    """The editor session reads only its kit folder, so it gets a copy of the sheet."""
    if actor() != "claude":
        return sheet
    name = f"{sheet_prefix(folder)}{sheet.name}"
    copy = installed_kit() / SHEETS / name
    replace_file(copy, sheet.read_bytes())
    return copy
