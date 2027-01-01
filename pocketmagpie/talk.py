import json
import re
import threading
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import AwareDatetime, Field

from pocketmagpie import chat, inbox, tools
from pocketmagpie.notes import checked_text
from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    active_folder,
    config,
    for_page,
    in_words,
    locked,
    one_line,
    saved_workflows,
)

MESSAGE_LENGTH = 4000
PROBLEM_LENGTH = 300
STOP_WAIT_SECONDS = 20
# The app has 2 s to close its connections and `tools.stop_pid` kills it after 5 s.
SHUTDOWN_STOP_SECONDS = 1
NEXT_DRAFT_MESSAGE = "Make the next draft."
PAGE_PROMPT = (
    "The user reads you on a web page, not in a terminal. Never ask them to type a "
    "command or to open a terminal: name the page's buttons instead, such as Make "
    "draft, Undo, Add a song, or the Yes and No of a request. Answer in one to three "
    "short plain sentences. To put clips in or take them out, use `pmag picks`. "
    f"When they say “{NEXT_DRAFT_MESSAGE}”, read `pmag brief --json`. With "
    "`one_pass` true and no draft, follow the one-pass skill; else follow "
    "`pmag picks list`, the open comments and a changed song, and render a draft. "
    "Either way, bring what is in `waiting` into the edit (brief skill, When they "
    "change the brief) and run `pmag brief done` before you show it. Say in one or two "
    "sentences what changed."
)
BUSY_IN_A_TERMINAL = (
    "Claude is open in a terminal window on this Mac, so this was not sent. Quit "
    "Claude there, run pmag app, then send it again."
)
NOT_SIGNED_IN = (
    "Claude Code isn't signed in on this Mac. Open Claude Code once, sign in, then "
    "send this again."
)
ENDED_EARLY = "Claude stopped before it finished."
CLOSED_IN_TERMINAL = "Claude in Terminal closed before it read this. Send it again."
ANOTHER_FOLDER = "Not sent, because another folder was opened."
PRINT_ARGS = ["-p", "--output-format", "stream-json", "--verbose"]
# The words Claude Code 2 prints when it has no sign-in, or no session to resume.
SIGN_IN_WORDS = re.compile(r"(?i)/login|not logged in|invalid api key|authentication")
SESSION_GONE_WORDS = "No conversation found"

Speaker = Literal["you", "claude", "pmag"]


class Line(State):
    from_: Speaker = Field(alias="from")
    text: str
    at: AwareDatetime


class Conversation(State):
    session: str | None = None
    lines: list[Line] = Field(default_factory=list)


def _line(speaker: Speaker, text: str, at: datetime | None = None) -> Line:
    facts = {"from": speaker, "text": text, "at": at or datetime.now().astimezone()}
    return Line.model_validate(facts)


def _path(folder: Folder) -> Path:
    return folder.artifacts / "talk.json"


def conversation(folder: Folder) -> Conversation:
    path = _path(folder)
    return Conversation.load(path) if path.exists() else Conversation()


@contextmanager
def _changed(folder: Folder) -> Iterator[Conversation]:
    with locked(folder.artifacts / "stamps/talk.lock"):
        saved = conversation(folder)
        yield saved
        saved.save(_path(folder))


def _add(folder: Folder, line: Line | None = None, session: str | None = None) -> None:
    with _changed(folder) as saved:
        saved.lines += [line] if line else []
        saved.session = session or saved.session


def _keep(message: inbox.Message, problem: str | None = None) -> None:
    folder = Folder(message.folder, message.workflow)
    said = _line("you", message.text, message.at)
    with _changed(folder) as saved:
        if said in saved.lines:
            return
        saved.lines.append(said)
        if problem:
            saved.lines.append(_line("pmag", for_page(problem)))


def read_from_page() -> list[inbox.Message]:
    read = []
    for message in inbox.take():
        is_open = config().active_folder == message.folder
        if is_open:
            read.append(message)
        with suppress(UserError, OSError):
            _keep(message, None if is_open else ANOTHER_FOLDER)
    return read


def _say_what_closed_chats_left(folder: Folder) -> None:
    inbox.move_out_what_closed_chats_left(
        folder, lambda message: _keep(message, CLOSED_IN_TERMINAL)
    )


def _forget_session(folder: Folder) -> None:
    with _changed(folder) as saved:
        saved.session = None


def _kit_permissions() -> list[str]:
    # Claude Code 2.1.357 ignores the allow rules and the default mode of a project's
    # settings with -p until someone has trusted the folder in a terminal.
    saved = json.loads((chat.KIT / ".claude/settings.json").read_text())["permissions"]
    allowed = ",".join(saved["allow"])
    return ["--permission-mode", saved["defaultMode"], "--allowedTools", allowed]


def command(session: str | None) -> list[str]:
    settings = chat.COMMAND[: chat.COMMAND.index("--")]
    resume = ["--resume", session] if session else []
    return [
        *settings,
        *_kit_permissions(),
        *PRINT_ARGS,
        "--append-system-prompt",
        PAGE_PROMPT,
        *resume,
    ]


def _env(folder: Folder) -> dict[str, str]:
    return chat.session_env() | {"PMAG_WORKFLOW": folder.workflow}


class Outcome(NamedTuple):
    problem: str | None
    session_gone: bool


def _is_from_a_subagent(event: dict[str, Any]) -> bool:
    return bool(event.get("parent_tool_use_id"))


def _is_claude_codes_own_error(event: dict[str, Any]) -> bool:
    return bool(event.get("error"))


class _Reader:
    def __init__(self, folder: Folder) -> None:
        self.folder = folder
        self.plain: list[str] = []
        self.said = False
        self.result: dict[str, Any] | None = None

    def read(self, lines: list[str]) -> None:
        for text in lines:
            try:
                event = json.loads(text)
            except ValueError:
                event = None
            if isinstance(event, dict):
                self._event(event)
            elif text.strip():
                self.plain.append(text.strip())

    def _event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            _add(self.folder, session=event.get("session_id"))
        elif kind == "assistant":
            self._assistant(event)
        elif kind == "result":
            self.result = event
            if not event.get("is_error"):
                _add(self.folder, session=event.get("session_id"))

    def _assistant(self, event: dict[str, Any]) -> None:
        if _is_from_a_subagent(event) or _is_claude_codes_own_error(event):
            return
        for block in event.get("message", {}).get("content", []):
            if block.get("type") == "text" and (words := block["text"].strip()):
                _add(self.folder, _line("claude", words))
                self.said = True

    def outcome(self) -> Outcome:
        result = self.result
        if result and not result.get("is_error"):
            return Outcome(None, False)
        errors = [str(each) for each in (result or {}).get("errors", [])]
        words = [str((result or {}).get("result") or ""), *errors, *self.plain]
        everything = " ".join(filter(None, words))
        gone = not self.said and SESSION_GONE_WORDS in everything
        if SIGN_IN_WORDS.search(everything):
            return Outcome(NOT_SIGNED_IN, False)
        told = [each for each in (words[0], *errors) if each]
        last = next(iter(told or self.plain[::-1]), "")
        problem = f"{ENDED_EARLY} {last}".strip()
        return Outcome(problem[:PROBLEM_LENGTH], gone)


class Queued(NamedTuple):
    folder: Folder
    line: Line


class Talk:
    def __init__(
        self, still_to_tell: Callable[[Folder], list[str]] = lambda folder: []
    ) -> None:
        self._still_to_tell = still_to_tell
        self._lock = threading.Lock()
        self._queue: deque[Queued] = deque()
        self._worker: threading.Thread | None = None
        self._folder: Path | None = None
        self._artifacts: Path | None = None
        self._process: tools.Streaming | None = None
        self._stopped = threading.Event()
        self._turn_over = threading.Event()

    def state(self, folder: Folder) -> dict[str, Any]:
        _say_what_closed_chats_left(folder)
        with self._lock:
            queued = [
                each.line
                for each in self._queue
                if each.folder.artifacts == folder.artifacts
            ]
            queued += [
                _line("you", each.text, each.at)
                for each in inbox.unread()
                if each.is_in(folder)
            ]
            working = self._is_working_in(folder)
        said = [each.model_dump(mode="json") for each in conversation(folder).lines]
        waiting = [each.model_dump(mode="json") | {"waiting": True} for each in queued]
        return {
            "lines": said + waiting,
            "working": working,
            "in_terminal": chat.is_running_in_a_terminal(),
            "terminal_listens": inbox.terminal_listens(),
        }

    def is_working_on(self, folder: Folder) -> bool:
        with self._lock:
            return self._is_working_in(folder)

    def _is_working_in(self, folder: Folder) -> bool:
        return self._worker is not None and self._artifacts == folder.artifacts

    def bring_from_terminal(self, folder: Folder) -> None:
        where = Folder(folder.root, saved_workflows(folder.root).claude_is_on())
        unread = inbox.take()
        try:
            if session := chat.end_in_terminal_and_give_session():
                _add(where, session=session)
            unread = [each for each in unread if not self._sent_or_kept(each)]
        finally:
            inbox.put_back(unread)

    def _sent_or_kept(self, message: inbox.Message) -> bool:
        try:
            self.send(Folder(message.folder, message.workflow), message.text)
        except (UserError, OSError) as error:
            try:
                _keep(message, in_words(error))
            except (UserError, OSError):
                return False
        return True

    def send(self, folder: Folder, text: str) -> None:
        text = checked_text(text, MESSAGE_LENGTH, "A message", minimum=1, lines=True)
        chat.require_claude()
        item = Queued(folder, _line("you", text))
        if inbox.terminal_listens():
            inbox.add(folder, text, item.line.at)
            return
        with self._lock:
            if self._worker:
                self._queue.append(item)
                return
            held = chat.chat_lock(page=True)
            try:
                held.__enter__()
            except UserError:
                raise UserError(BUSY_IN_A_TERMINAL) from None
            try:
                chat.install_kit()
                _add(folder, item.line)
                self._begin_turn(folder)
                self._worker = threading.Thread(
                    target=self._work, args=[item, held], daemon=True
                )
                self._worker.start()
            except BaseException:
                self._worker = None
                held.__exit__(None, None, None)
                raise

    def _begin_turn(self, folder: Folder) -> None:
        self._folder, self._artifacts = folder.root, folder.artifacts
        self._stopped, self._turn_over = threading.Event(), threading.Event()

    def _next_or_let_go(self, held: Any) -> Queued | None:
        with self._lock:
            over = self._turn_over
            if self._queue:
                item = self._queue.popleft()
                self._begin_turn(item.folder)
            else:
                item = None
                held.__exit__(None, None, None)
                self._worker = None
            over.set()
            return item

    def _work(self, item: Queued, held: Any) -> None:
        try:
            self._turn(item, unsaved=False)
            while following := self._next_or_let_go(held):
                self._turn(following, unsaved=True)
        except BaseException:
            with self._lock:
                held.__exit__(None, None, None)
                self._worker = None
                self._queue.clear()
                self._turn_over.set()
            raise

    def _turn(self, item: Queued, *, unsaved: bool) -> None:
        folder, stopped = item.folder, self._stopped
        try:
            if unsaved:
                _add(folder, item.line)
                unsaved = False
            if active_folder().root != folder.root:
                _add(folder, _line("pmag", ANOTHER_FOLDER))
                return
            session = conversation(folder).session
            said = item.line.text
            still = self._still_to_tell(folder)
            with self._lock:
                queued = {
                    each.line.text
                    for each in self._queue
                    if each.folder.artifacts == folder.artifacts
                }
            unheard = [each for each in still if each != said and each not in queued]
            text = "\n\n".join([said, *unheard])
            outcome = self._ask(folder, text, session, stopped)
            if outcome.session_gone and session and not stopped.is_set():
                _forget_session(folder)
                outcome = self._ask(folder, text, None, stopped)
            if outcome.problem and not stopped.is_set():
                _add(folder, _line("pmag", for_page(outcome.problem)))
        except Exception as error:  # noqa: BLE001
            with suppress(Exception):
                if unsaved:
                    _add(folder, item.line)
                _add(folder, _line("pmag", for_page(one_line(error))))

    def _ask(
        self, folder: Folder, text: str, session: str | None, stopped: threading.Event
    ) -> Outcome:
        reader = _Reader(folder)
        with self._lock:
            if stopped.is_set():
                return Outcome(None, False)
            self._process = tools.start_streaming(
                command(session), _env(folder), chat.installed_kit(), text
            )
        try:
            tools.stream_lines(self._process, reader.read)
        finally:
            tools.stop_process(self._process)
            with self._lock:
                self._process = None
        return reader.outcome()

    def interrupt(self) -> None:
        # A signal handler calls this, where waiting for the lock could deadlock.
        self._queue.clear()
        self._stopped.set()
        if process := self._process:
            tools.interrupt(process)

    def stop(
        self, only: Folder | None = None, step_seconds: float | None = None
    ) -> list[str]:
        with self._lock:
            mine = [
                each
                for each in self._queue
                if not only or each.folder.artifacts == only.artifacts
            ]
            dropped = [each.line.text for each in mine]
            self._queue = deque(each for each in self._queue if each not in mine)
            if only and self._artifacts != only.artifacts:
                return dropped
            self._stopped.set()
            process = self._process
            turn_over = self._turn_over if self._worker else None
        if process:
            tools.stop_process(process, seconds=step_seconds or tools.STOP_SECONDS)
        if turn_over:
            turn_over.wait(step_seconds or STOP_WAIT_SECONDS)
        return dropped

    def stop_work_elsewhere(self, folder: Path) -> None:
        with self._lock:
            elsewhere = self._worker is not None and self._folder != folder
        if elsewhere:
            self.stop()
