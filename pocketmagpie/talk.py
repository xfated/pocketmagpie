import json
import re
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NamedTuple

from pydantic import AwareDatetime, Field

from pocketmagpie import chat, tools
from pocketmagpie.notes import is_invisible, place_rule
from pocketmagpie.state import (
    Folder,
    State,
    UserError,
    active_folder,
    locked,
    one_line,
)

MESSAGE_LENGTH = 4000
PROBLEM_LENGTH = 300
STOP_WAIT_SECONDS = 20
PAGE_PROMPT = (
    "The user reads you on a web page, not in a terminal. Never ask them to type a "
    "command or to open a terminal: name the page's buttons instead, such as Make "
    "draft, Undo, Add a song, or the Yes and No of a request. Answer in one to three "
    "short plain sentences. To put clips in or take them out, use `pmag picks`."
)
NEXT_DRAFT_MESSAGE = (
    "Make the next draft. Follow `pmag picks list` and the open comments, render a "
    "draft, and say in one or two sentences what changed."
)
BUSY_IN_A_TERMINAL = (
    "Claude is busy in a terminal window on this Mac, so this was not sent. Quit "
    "Claude there, then send it again."
)
NOT_SIGNED_IN = (
    "Claude Code isn't signed in on this Mac. Open Claude Code once, sign in, then "
    "send this again."
)
ENDED_EARLY = "Claude stopped before it finished."
ANOTHER_FOLDER = "Not sent, because another folder was opened."
NEW_SESSION_ARGS = ["-p", "--output-format", "stream-json", "--verbose"]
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


def _line(speaker: Speaker, text: str) -> Line:
    facts = {"from": speaker, "text": text, "at": datetime.now().astimezone()}
    return Line.model_validate(facts)


def _path(folder: Folder) -> Path:
    return folder.state / "talk.json"


def conversation(folder: Folder) -> Conversation:
    path = _path(folder)
    return Conversation.load(path) if path.exists() else Conversation()


def _add(folder: Folder, line: Line | None = None, session: str | None = None) -> None:
    with locked(folder.state / "stamps/talk.lock"):
        saved = conversation(folder)
        saved.lines += [line] if line else []
        saved.session = session or saved.session
        saved.save(_path(folder))


def _forget_session(folder: Folder) -> None:
    with locked(folder.state / "stamps/talk.lock"):
        saved = conversation(folder)
        saved.session = None
        saved.save(_path(folder))


def _checked_message(text: str) -> str:
    text = text.strip()
    if not 1 <= len(text) <= MESSAGE_LENGTH:
        raise UserError(f"A message has 1 to {MESSAGE_LENGTH:,} characters.")
    if any(is_invisible(char) for char in text if char not in "\r\n\t"):
        raise UserError("A message is visible text.")
    if rule := place_rule(text):
        raise UserError(
            "Saved text never says where a clip was filmed, and this has "
            f"{rule}. Fix: describe what is seen instead"
        )
    return text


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
        *NEW_SESSION_ARGS,
        "--append-system-prompt",
        PAGE_PROMPT,
        *resume,
    ]


class Outcome(NamedTuple):
    problem: str | None
    session_gone: bool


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
        # A subagent's words, and Claude Code's own error messages, are not the answer.
        if event.get("parent_tool_use_id") or event.get("error"):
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
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._queue: deque[Queued] = deque()
        self._worker: threading.Thread | None = None
        self._folder: Path | None = None
        self._process: tools.Streaming | None = None
        self._stopped = threading.Event()

    def state(self, folder: Folder) -> dict[str, Any]:
        with self._lock:
            queued = [
                each.line for each in self._queue if each.folder.root == folder.root
            ]
            working = self._worker is not None and self._folder == folder.root
        said = [each.model_dump(mode="json") for each in conversation(folder).lines]
        waiting = [each.model_dump(mode="json") | {"waiting": True} for each in queued]
        return {"lines": said + waiting, "working": working, "waiting": bool(queued)}

    def send(self, folder: Folder, text: str) -> None:
        text = _checked_message(text)
        chat.require_claude()
        item = Queued(folder, _line("you", text))
        with self._lock:
            if self._worker:
                self._queue.append(item)
                return
            held = chat.chat_lock()
            try:
                held.__enter__()
            except UserError:
                raise UserError(BUSY_IN_A_TERMINAL) from None
            try:
                chat.install_kit()
                _add(folder, item.line)
                self._folder, self._stopped = folder.root, threading.Event()
                self._worker = threading.Thread(
                    target=self._work, args=[item, held], daemon=True
                )
                self._worker.start()
            except BaseException:
                self._worker = None
                held.__exit__(None, None, None)
                raise

    def _work(self, item: Queued, held: Any) -> None:
        try:
            while True:
                self._turn(item)
                with self._lock:
                    if not self._queue:
                        # Released under the lock, so the next send can take it.
                        held.__exit__(None, None, None)
                        self._worker = None
                        return
                    item = self._queue.popleft()
                    self._folder, self._stopped = item.folder.root, threading.Event()
                _add(item.folder, item.line)
        except BaseException:
            with self._lock:
                held.__exit__(None, None, None)
                self._worker = None
                self._queue.clear()
            raise

    def _turn(self, item: Queued) -> None:
        folder, stopped = item.folder, self._stopped
        try:
            if active_folder().root != folder.root:
                _add(folder, _line("pmag", ANOTHER_FOLDER))
                return
            session = conversation(folder).session
            outcome = self._ask(folder, item.line.text, session, stopped)
            if outcome.session_gone and session and not stopped.is_set():
                _forget_session(folder)
                outcome = self._ask(folder, item.line.text, None, stopped)
            if outcome.problem and not stopped.is_set():
                _add(folder, _line("pmag", outcome.problem))
        except Exception as error:  # noqa: BLE001
            _add(folder, _line("pmag", one_line(error)))

    def _ask(
        self, folder: Folder, text: str, session: str | None, stopped: threading.Event
    ) -> Outcome:
        reader = _Reader(folder)
        with self._lock:
            if stopped.is_set():
                return Outcome(None, False)
            self._process = tools.start_streaming(
                command(session), chat.session_env(), chat.installed_kit(), text
            )
        try:
            tools.stream_lines(self._process, reader.read)
        finally:
            tools.stop_process(self._process)
            with self._lock:
                self._process = None
        return reader.outcome()

    def stop(self) -> None:
        with self._lock:
            self._queue.clear()
            self._stopped.set()
            worker, process = self._worker, self._process
        if process:
            tools.stop_process(process)
        if worker:
            worker.join(STOP_WAIT_SECONDS)

    def stop_work_elsewhere(self, folder: Path) -> None:
        with self._lock:
            elsewhere = self._worker is not None and self._folder != folder
        if elsewhere:
            self.stop()
