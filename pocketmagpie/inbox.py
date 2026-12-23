import fcntl
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from pydantic import AwareDatetime, Field

from pocketmagpie import chat
from pocketmagpie.state import Folder, State, locked, replace_file

WAKE_POLL_SECONDS = 0.5
# Claude Code wakes Claude when a hook with asyncRewake ends with this code.
WAKE_CODE = 2
WAKE_WORDS = (
    "The user pressed a button or wrote to you on the PocketMagpie page. "
    "Read it with `pmag inbox --json`, then do it."
)


class Message(State):
    folder: Path
    track: str
    text: str
    at: AwareDatetime
    told: bool = False

    def is_in(self, folder: Folder) -> bool:
        return (self.folder, self.track) == (folder.root, folder.track)


class Inbox(State):
    messages: list[Message] = Field(default_factory=list)


def _path() -> Path:
    return Path.home() / ".pocketmagpie/inbox.json"


def _listener_path() -> Path:
    return Path.home() / ".pocketmagpie/inbox-listener"


def unread() -> list[Message]:
    return Inbox.load(_path()).messages if _path().exists() else []


@contextmanager
def _changed() -> Iterator[Inbox]:
    with locked(_path().with_suffix(".lock")):
        kept = Inbox(messages=unread())
        yield kept
        kept.save(_path())


def add(folder: Folder, text: str, at: datetime) -> None:
    with _changed() as kept:
        if not any(
            each.is_in(folder) and each.text == text and not each.told
            for each in kept.messages
        ):
            kept.messages.append(
                Message(folder=folder.root, track=folder.track, text=text, at=at)
            )


def take() -> list[Message]:
    if not unread():
        return []
    with _changed() as kept:
        taken, kept.messages = kept.messages, []
        return taken


def put_back(messages: list[Message]) -> None:
    if messages:
        with _changed() as kept:
            kept.messages = [*messages, *kept.messages]


def _name(running: chat.RunningChat) -> str:
    return f"{running.pid} {running.started}"


def terminal_listens() -> bool:
    running = chat.running_chat()
    if not running or running.page:
        return False
    try:
        return _listener_path().read_text() == _name(running)
    except OSError:
        return False


def _tell_of_new() -> bool:
    if all(each.told for each in unread()):
        return False
    with _changed() as kept:
        new = [each for each in kept.messages if not each.told]
        for each in new:
            each.told = True
        return bool(new)


def wait_to_wake_claude() -> bool:
    running = chat.running_chat()
    if not running or running.page:
        return False
    fd = os.open(_listener_path().with_suffix(".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        replace_file(_listener_path(), _name(running).encode())
        while chat.running_chat() == running:
            if _tell_of_new():
                return True
            time.sleep(WAKE_POLL_SECONDS)
        return False
    finally:
        os.close(fd)
