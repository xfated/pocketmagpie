import fcntl
import glob
import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import socket
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from types import FrameType
from typing import NamedTuple

from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from pocketmagpie import tools
from pocketmagpie.project import video_prefix
from pocketmagpie.scan import scanned_videos
from pocketmagpie.state import (
    SIGNAL_EXIT_CODES,
    Folder,
    State,
    UserError,
    actor,
    config,
    open_folder,
    refuse_claude,
    replace_file,
    tilde,
    unpin_claude,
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
    "Bash,Read,Skill,Agent,WebSearch",
    "--",
    FIRST_MESSAGE,
]
STRAY_NAMES = ("CLAUDE.md", "CLAUDE.local.md")
STRAY_SEARCH_STOP = Path("/")
CLAUDE_MISSING = (
    "Claude Code isn't installed. Fix: install it from https://claude.com/claude-code"
)
TRUST_NOTE = (
    "Claude Code asks once whether to trust this folder. Every pmag command is "
    "refused until you say yes."
)
APP_START_SECONDS = 2 * tools.BROWSER_OPEN_SECONDS + 5
APP_POLL_SECONDS = 0.1
APP_COMMAND = re.compile(
    r"^(?:\S*/)?python[\d.]* (?:-m pocketmagpie|\S*/(?:pmag|pocketmagpie)) app(?: |$)",
    re.IGNORECASE,
)
PAGE_PATH = "/api/page"
APP_TITLE = b"<title>PocketMagpie</title>"
MAX_PAGE_BYTES = 4096
MAX_LOCK_BYTES = 1000
MOVE_SIGNAL = signal.SIGUSR1
MOVE_SECONDS = 15
MOVE_AGAIN_SECONDS = 2
MOVED_NOTE = "Claude and this conversation moved to the PocketMagpie page."
CANNOT_MOVE = (
    "Claude in Terminal was started by an older pmag, so it can't move here. Quit "
    "Claude there, run pmag app, then try again."
)
STILL_IN_A_TERMINAL = "Claude is still open in Terminal. Quit it there, then try again."
ALREADY_RUNNING = (
    "Claude is already running in another terminal. "
    "Fix: go back to it, or quit it first."
)
PAGE_WORKING = (
    "Claude is working in the PocketMagpie page. "
    "Fix: wait until it is done, or press Stop there."
)


def kit_skills() -> list[str]:
    return sorted(
        each.name for each in (KIT / ".claude/skills").iterdir() if each.is_dir()
    )


def refuse_unknown_skill(name: str) -> None:
    known = kit_skills()
    if name not in known:
        raise UserError(f"That isn't a kit skill. Fix: one of {', '.join(known)}")


def kit_page(name: str) -> Path:
    skill, _, page = name.partition("/")
    refuse_unknown_skill(skill)
    beside = {each.stem: each for each in (KIT / ".claude/skills" / skill).glob("*.md")}
    if page and page not in beside:
        pages = ", ".join(sorted(beside.keys() - {"SKILL"}))
        raise UserError(f"{skill} has no page {page}. Fix: one of {pages or 'none'}")
    return beside[page or "SKILL"]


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


def loaded_by_claude_code(name: Path) -> bool:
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
    return {name for name in found if loaded_by_claude_code(name)} - wanted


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
    yours = sorted(strays - before) if before else []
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


class PageAnswer(State):
    opened: bool


def reopen_page(port: int) -> bool | None:
    connection = http.client.HTTPConnection(
        "127.0.0.1", port, timeout=APP_START_SECONDS
    )
    try:
        connection.request(
            "POST", PAGE_PATH, headers={"Origin": f"http://127.0.0.1:{port}"}
        )
        answer = connection.getresponse()
        body = answer.read(MAX_PAGE_BYTES)
        return (
            PageAnswer.model_validate_json(body).opened
            if answer.status == 200
            else None
        )
    except (OSError, http.client.HTTPException, ValidationError):
        return None
    finally:
        connection.close()


class Reopened(NamedTuple):
    url: str
    opened: bool
    note: str


def reopen(port: int, restart: str) -> Reopened:
    url = f"http://127.0.0.1:{port}"
    opened = reopen_page(port)
    if opened is None:
        raise UserError(
            f"The app at {url} is running but didn't open its page. Fix: {restart}"
        )
    note = f"Opened the page again at {url}." if opened else no_browser_note(url)
    return Reopened(url, opened, note)


def stop_app(port: int) -> bool:
    pids = tools.listening_pids(port)
    for pid in pids:
        if not APP_COMMAND.search(tools.command_of(pid)):
            raise UserError(
                f"Port {port} is used by something that isn't the PocketMagpie app. "
                "Fix: quit it yourself, or start PocketMagpie with "
                "pmag shell --port <number>."
            )
    for pid in pids:
        tools.stop_pid(pid)
    return bool(pids)


def hung_app(port: int) -> bool:
    try:
        return any(
            APP_COMMAND.search(tools.command_of(pid))
            for pid in tools.listening_pids(port)
        )
    except UserError:
        return False


def not_answering(port: int, restart: str) -> str:
    return f"The app at http://127.0.0.1:{port} isn't answering. Fix: {restart}"


def _port_taken(port: int, again: str, restart: str) -> str:
    if is_pocketmagpie(port):
        return f"The app may already be running at http://127.0.0.1:{port}."
    if hung_app(port):
        return not_answering(port, restart)
    return (
        f"Something is already using port {port}, so the app didn't start. Fix: if it "
        f"isn't PocketMagpie, quit and run {again} --port <number>."
    )


def _app_start_file() -> Path:
    return Path.home() / ".pocketmagpie/app-start.json"


def app_log_file() -> Path:
    return Path.home() / ".pocketmagpie/app.log"


def say(note: str | None) -> None:
    if note:
        print(note, flush=True)


def start_app(
    port: int, report: Callable[[str], None], again: str, restart: str
) -> tools.Detached | None:
    if port_in_use(port):
        report(_port_taken(port, again, restart))
        return None
    return tools.Detached(
        [sys.executable, "-m", "pocketmagpie", "app", "--json", "--port", str(port)],
        output=_app_start_file(),
        errors=app_log_file(),
    )


def no_browser_note(url: str) -> str:
    return (
        f"Couldn't open a browser. Open {url} yourself to watch. "
        "To comment, start the app again once Chrome can open."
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
        say(
            f"The app didn't start. Fix: see {tilde(app_log_file())}, "
            "or run pmag app in another terminal."
        )
        return
    say(f"PocketMagpie is at {answer.url}")
    if not answer.opened:
        say(no_browser_note(answer.url))


class RunningChat(State):
    pid: int
    pane: str | None
    started: AwareDatetime | None = None
    page: bool = Field(default=False, exclude_if=lambda page: not page)
    session: str | None = Field(default=None, exclude_if=lambda session: not session)


def busy_words(running: RunningChat) -> str:
    return PAGE_WORKING if running.page else ALREADY_RUNNING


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


def is_running() -> bool:
    return running_chat() is not None


def terminal_chat() -> RunningChat | None:
    running = running_chat()
    return running if running and not running.page else None


def is_running_in_a_terminal() -> bool:
    return terminal_chat() is not None


def end_in_terminal_and_give_session() -> str | None:
    running = terminal_chat()
    if not running:
        return None
    if not running.session:
        raise UserError(CANNOT_MOVE)
    begun = asked = time.monotonic()
    _ask_to_move(running)
    while is_running_in_a_terminal():
        now = time.monotonic()
        if now > begun + MOVE_SECONDS:
            raise UserError(STILL_IN_A_TERMINAL)
        if now > asked + MOVE_AGAIN_SECONDS:
            asked = now
            _ask_to_move(running)
        time.sleep(APP_POLL_SECONDS)
    return _latest_session(running)


def _ask_to_move(running: RunningChat) -> None:
    with suppress(ProcessLookupError):
        os.kill(running.pid, MOVE_SIGNAL)


class HookFacts(BaseModel):
    session_id: str


def _latest_session(running: RunningChat) -> str | None:
    # /clear and /resume start another session. The kit's SessionStart hook saves its id.
    saved = Path.home() / ".pocketmagpie/chat-session.json"
    try:
        if running.started and saved.stat().st_mtime >= running.started.timestamp():
            return HookFacts.model_validate_json(saved.read_text()).session_id
    except (OSError, ValidationError):
        pass
    return running.session


@contextmanager
def _moving_when_asked() -> Iterator[threading.Event]:
    moved = threading.Event()

    def move(number: int, frame: FrameType | None) -> None:
        moved.set()
        tools.end_attached()

    before = signal.signal(MOVE_SIGNAL, move)
    try:
        yield moved
    finally:
        signal.signal(MOVE_SIGNAL, before)


def _written_by_holder(fd: int) -> RunningChat:
    try:
        return RunningChat.model_validate_json(os.pread(fd, MAX_LOCK_BYTES, 0))
    except ValidationError:
        return RunningChat(pid=0, pane=None)


def _pane() -> str | None:
    env = os.environ
    return env.get("TMUX_PANE") if env.get("TMUX") else None


@contextmanager
def chat_lock(*, page: bool = False, session: str | None = None) -> Iterator[None]:
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise UserError(busy_words(_written_by_holder(fd))) from None
        mine = RunningChat(
            pid=os.getpid(),
            pane=None if page else _pane(),
            started=datetime.now().astimezone(),
            page=page,
            session=session,
        )
        os.ftruncate(fd, 0)
        os.pwrite(fd, mine.model_dump_json().encode(), 0)
        yield
    finally:
        os.close(fd)


def session_env() -> dict[str, str]:
    return dict(os.environ) | {"PMAG_ACTOR": "claude"}


def is_failure_exit(code: int) -> bool:
    return bool(code) and code not in SIGNAL_EXIT_CODES


def claude_failed_note(code: int, then: str) -> str:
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


def stray_instructions(kit: Path) -> list[Path]:
    stops = (STRAY_SEARCH_STOP, STRAY_SEARCH_STOP.resolve())
    chains = (kit.parents, kit.resolve().parents)
    folders = dict.fromkeys(
        folder
        for chain in chains
        for folder in chain
        if any(folder.is_relative_to(stop) for stop in stops)
    )
    found: dict[Path, Path] = {}
    for folder in folders:
        for name in STRAY_NAMES:
            if (file := folder / name).is_file():
                found.setdefault(file.resolve(), file)
    return list(found.values())


def refuse_stray_instructions() -> None:
    strays = stray_instructions(installed_kit())
    if not strays:
        return
    names = [tilde(file) for file in strays]
    first = names[0]
    if len(names) == 1:
        subject, fix = (
            "A CLAUDE.md",
            f"move it out of the way, for example mv {first} {first}.off",
        )
    else:
        subject, fix = (
            "CLAUDE.md files",
            f"rename each one, for example mv {first} {first}.off",
        )
    raise UserError(
        f"{subject} above the editor kit would add instructions to every editor "
        f"session: {', '.join(names)}. Fix: {fix}, then run pmag chat again."
    )


def require_claude() -> None:
    if not shutil.which("claude"):
        raise UserError(CLAUDE_MISSING)
    refuse_stray_instructions()


def _start_on_the_workflow_the_user_is_on() -> None:
    with suppress(UserError, OSError):
        found = config()
        folders = [found.active_folder, *found.recent_folders]
        unpin_claude(dict.fromkeys(root for root in folders if root))


def start(port: int, wait: str | None) -> int:
    require_claude()
    session = str(uuid.uuid4())
    command = [COMMAND[0], "--session-id", session, *COMMAND[1:]]
    with _moving_when_asked() as moved, chat_lock(session=session):
        _start_on_the_workflow_the_user_is_on()
        app = None
        try:
            say(TRUST_NOTE)
            app = start_app(port, say, "pmag chat", "pmag app --restart")
            if app:
                _say_where_the_app_is(app)
            code = 0
            if not moved.is_set():
                code = tools.run_attached(command, installed_kit(), session_env())
        finally:
            if app and not moved.is_set():
                app.stop()
    if moved.is_set():
        say(MOVED_NOTE)
        return 0
    if is_failure_exit(code):
        note = claude_failed_note(code, "/ai" if wait else "pmag chat")
        if wait:
            wait_for_enter(f"{note} {wait}", code)
        else:
            say(note)
    return code


def sheet_prefix(folder: Folder) -> str:
    place = hashlib.sha256(str(folder.root).encode()).hexdigest()[:8]
    return f"{video_prefix(folder)}-{place}-"


def share_sheet(folder: Folder, sheet: Path, named: str | None = None) -> Path:
    """The editor session reads only its kit folder, so it gets a copy of the sheet."""
    if actor() != "claude":
        return sheet
    name = f"{sheet_prefix(folder)}{named or sheet.name}"
    copy = installed_kit() / SHEETS / name
    replace_file(copy, sheet.read_bytes())
    return copy


class NothingStarted(Exception):
    pass


def unreadable(root: Path) -> str:
    return (
        f"You can't read {tilde(root)}: permission denied. Fix: give yourself access "
        "to it, or pmag open another folder."
    )


def at_a_terminal() -> bool:
    return bool(sys.stdin and sys.stdout and sys.stdin.isatty() and sys.stdout.isatty())


def recent_folders() -> tuple[list[Folder], list[Path]]:
    reached, not_reached = [], []
    for path in config().recent_folders:
        try:
            reached.append(Folder(path))
        except (UserError, OSError):
            not_reached.append(path)
    return reached, not_reached


def _clips_text(folder: Folder) -> str:
    try:
        clips = scanned_videos(folder)
    except OSError:
        return "can't read"
    return "not scanned" if clips is None else f"{clips} clips"


def _complete_path(text: str, state: int) -> str | None:
    matches = sorted(
        f"{match}/" if Path(match).is_dir() else match
        for match in glob.glob(f"{glob.escape(os.path.expanduser(text))}*")
    )
    return matches[state] if state < len(matches) else None


def _tab_completes_paths() -> None:
    try:
        import readline
    except ImportError:
        return
    readline.set_completer(_complete_path)
    readline.set_completer_delims(" \t\n")
    # macOS Python uses libedit, which binds Tab with "bind ^I rl_complete", not "tab: complete".
    readline.parse_and_bind(
        "bind ^I rl_complete"
        if "libedit" in (readline.__doc__ or "")
        else "tab: complete"
    )


def _question(recent: list[Folder]) -> str:
    lines = ["Which folder of videos?"]
    lines += [
        f"  {number}  {tilde(each.root)}   {_clips_text(each)}"
        for number, each in enumerate(recent, 1)
    ]
    lines.append(
        "Type a number, or a folder path (Tab completes):"
        if recent
        else "Type a folder path (Tab completes):"
    )
    return "\n".join(lines)


def _expanded(text: str) -> Path:
    try:
        return Path(text).expanduser()
    except RuntimeError:
        raise UserError(f"There is no such home folder: {text}") from None


def _typed_path(answer: str) -> Path:
    path = _expanded(answer)
    if path.exists():
        return path.resolve()
    try:
        words = shlex.split(answer)
    except ValueError:
        words = []
    if len(words) == 1:
        path = _expanded(words[0])
    return path.resolve()


def _chosen(answer: str, recent: list[Folder]) -> Folder:
    if answer.isdecimal():
        number = int(answer)
        if not 1 <= number <= len(recent):
            raise UserError(f"There is no folder number {number}.")
        return recent[number - 1]
    path = Path(answer)
    try:
        path = _typed_path(answer)
        return Folder(path)
    except PermissionError as error:
        raise UserError(unreadable(path)) from error
    except RuntimeError as error:
        raise UserError(f"Can't open {answer}: {error}") from None


def ask_for_folder() -> Path:
    recent, _ = recent_folders()
    print(_question(recent), flush=True)
    _tab_completes_paths()
    try:
        while True:
            answer = input("> ").strip()
            if not answer:
                continue
            try:
                return _chosen(answer, recent).root
            except UserError as error:
                print(error, flush=True)
    except (EOFError, KeyboardInterrupt):
        print("\nNothing started.", flush=True)
        raise NothingStarted from None


def open_and_announce(path: Path) -> Path:
    folder = open_folder(path)
    note = f"Working on {tilde(folder.root)}."
    if scanned_videos(folder) is None:
        note += " New project: Claude starts with a scan."
    say(note)
    return folder.root
