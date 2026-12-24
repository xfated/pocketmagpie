import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import datetime
from pathlib import Path

from pydantic import AliasChoices, AwareDatetime, Field

from pocketmagpie import chat
from pocketmagpie.state import Busy, Folder, State, UserError, locked, replace_file

# Claude Code wakes Claude when a hook with asyncRewake ends with this code.
WAKE_CODE = 2
WAKE_POLL_SECONDS = 0.5
WAKE_WORDS = (
    "The user pressed a button or wrote to you on the PocketMagpie page. "
    "Read it with `pmag inbox --json`, then do it."
)


class Message(State):
    folder: Path
    # Messages that waited while pmag was updated call it a track.
    workflow: str = Field(validation_alias=AliasChoices("workflow", "track"))
    text: str
    at: AwareDatetime
    chat_id: str
    told: bool = False

    def is_in(self, folder: Folder) -> bool:
        return (self.folder, self.workflow) == (folder.root, folder.workflow)

    def asks_the_same_as(self, other: "Message") -> bool:
        return (self.folder, self.workflow, self.text, self.chat_id) == (
            other.folder,
            other.workflow,
            other.text,
            other.chat_id,
        )


class Inbox(State):
    messages: list[Message] = Field(default_factory=list)


def _path() -> Path:
    return Path.home() / ".pocketmagpie/inbox.json"


def _listener_path() -> Path:
    return Path.home() / ".pocketmagpie/inbox-listener"


def _kept() -> list[Message]:
    try:
        return Inbox.load(_path()).messages if _path().exists() else []
    except UserError:
        return []


@contextmanager
def _changed() -> Iterator[Inbox]:
    with locked(_path().with_suffix(".lock")):
        kept = Inbox(messages=_kept())
        yield kept
        kept.save(_path())


def _chat_id(running: chat.RunningChat | None) -> str | None:
    return f"{running.pid} {running.started}" if running else None


def unread() -> list[Message]:
    now = _chat_id(chat.terminal_chat())
    return [each for each in _kept() if each.chat_id == now]


def add(folder: Folder, text: str, at: datetime) -> None:
    running = _chat_id(chat.terminal_chat())
    if not running:
        raise UserError("Claude in Terminal just closed. Fix: send it again.")
    new = Message(
        folder=folder.root, workflow=folder.workflow, text=text, at=at, chat_id=running
    )
    with _changed() as kept:
        for each in kept.messages:
            if each.asks_the_same_as(new):
                each.told = False
                return
        kept.messages.append(new)


def take() -> list[Message]:
    if not unread():
        return []
    now = _chat_id(chat.terminal_chat())
    with _changed() as kept:
        taken = [each for each in kept.messages if each.chat_id == now]
        kept.messages = [each for each in kept.messages if each.chat_id != now]
        return taken


def _first_left_by_a_closed_chat(
    messages: list[Message], folder: Folder
) -> Message | None:
    now = _chat_id(chat.terminal_chat())
    left = (each for each in messages if each.chat_id != now and each.is_in(folder))
    return next(left, None)


def move_out_what_closed_chats_left(
    folder: Folder, save: Callable[[Message], None]
) -> None:
    while _first_left_by_a_closed_chat(_kept(), folder):
        with _changed() as kept:
            if message := _first_left_by_a_closed_chat(kept.messages, folder):
                save(message)
                kept.messages.remove(message)


def put_back(messages: list[Message]) -> None:
    for each in messages:
        each.told = False
    if messages:
        with _changed() as kept:
            kept.messages = messages + [
                each
                for each in kept.messages
                if not any(map(each.asks_the_same_as, messages))
            ]


def terminal_listens() -> bool:
    running = _chat_id(chat.terminal_chat())
    try:
        return running is not None and _listener_path().read_text() == running
    except OSError:
        return False


def _tell_of_new(chat_id: str) -> bool:
    def is_new(message: Message) -> bool:
        return message.chat_id == chat_id and not message.told

    if not any(map(is_new, _kept())):
        return False
    with _changed() as kept:
        new = [each for each in kept.messages if is_new(each)]
        for each in new:
            each.told = True
        return bool(new)


def _listen(chat_id: str) -> bool:
    replace_file(_listener_path(), chat_id.encode())
    while _chat_id(chat.terminal_chat()) == chat_id:
        with suppress(UserError, OSError):
            if _tell_of_new(chat_id):
                return True
        time.sleep(WAKE_POLL_SECONDS)
    return False


def wait_to_wake_claude() -> bool:
    chat_id = _chat_id(chat.terminal_chat())
    if not chat_id:
        return False
    with suppress(Busy), locked(_listener_path().with_suffix(".lock"), patience=0):
        return _listen(chat_id)
    return False
