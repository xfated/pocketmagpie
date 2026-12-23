import asyncio
import itertools
import math
import os
import re
import shlex
import shutil
import signal
import sys
import threading
import time
import traceback
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import ClassVar, Literal, NamedTuple

from rich.cells import cell_len
from rich.console import Console
from rich.segment import Segment
from rich.style import Style
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.events import Key, MouseDown, MouseEvent, MouseMove, Resize
from textual.geometry import Size, clamp
from textual.message import Message
from textual.screen import Screen
from textual.strip import Strip
from textual.widget import Widget
from textual.widgets import Input, RichLog, Static
from textual.worker import get_current_worker

from pocketmagpie import chat, cli, health, pipeline, talk, tools, tracks
from pocketmagpie import watch as watching
from pocketmagpie.assemble import last_revision
from pocketmagpie.machines import asked_text
from pocketmagpie.notes import brief
from pocketmagpie.questions import questions
from pocketmagpie.send_request import QUOTED_INDENT
from pocketmagpie.state import (
    TERMINAL_ACTOR,
    Activity,
    Brief,
    Folder,
    UserError,
    active_folder,
    activities,
    config,
    in_words,
    printable,
    tilde,
)

Mode = Literal["manual", "watch", "beside"]

BUILT_INS = {
    "ai": "Talk to Claude, with this view beside it.",
    "app": "Start the app in the background, or open its page again. It stops when you quit.",
    "app restart": "Stop the app and start it again, for example after it crashed.",
    "help": "List the commands, or show the help of one: /help <command>.",
    "clear": "Clear the output.",
    "quit": "Close the shell.",
}
ALIASES = {"chat": "ai"}
SHELL_NOTE = "You are in the shell. Run pmag shell --watch in another terminal."
USE_A_COMMAND = "Use a /command, !command for the terminal, or /ai to talk to Claude."
TERMINAL_HELP = [
    "!<command>  Run a terminal command here, such as !ls. Full-screen programs such as vim and less don't work.",
    "!cd <folder>  Change the folder that terminal commands and pmag commands run in.",
    "A job left running with & is stopped when its command ends.",
]
NO_TERMINAL_COMMAND = "Type a terminal command after the !, such as !ls."
TERMINAL_CLASS = "-terminal"
GO_HOME = "Fix: !cd ~"
NO_PREVIOUS_FOLDER = "There is no previous folder yet. Fix: !cd <folder>"
WATCHING_NOTE = "Claude is working. Ctrl+Q closes this."
READ_ONLY_NOTE = "Keys do nothing here while Claude works."
BESIDE_NOTE = (
    "Claude is on the left. Type /reference add <file>, /song <file> or !ls here. "
    "Ctrl+B ←/→ switches."
)
BESIDE_NOTE_WITH_CLICK = BESIDE_NOTE + " Clicking works too."
CLAUDE_IS_ON_THE_LEFT = "Claude is already on the left. Fix: type to it there."
CLAUDE_IS_STILL_WORKING = (
    "Claude is still working. Fix: quit Claude first; this pane goes back to the shell."
)
IDLE_PLACEHOLDER = "/command, /help, or /ai"
BESIDE_PLACEHOLDER = "/command or !command"
CLAUDE_PANE_SHARE = "65%"
STATUS_STYLES = {
    "ready": "green",
    "stale": "yellow",
    "missing": "yellow",
    "failed": "red",
    "blocked": "red",
}
NO_TMUX_NOTE = "To watch what Claude does, run pmag shell --watch in a second terminal."
SPLIT_REFUSED = (
    "tmux couldn't split this window ({reason}). Fix: make the window wider, or update "
    "tmux to 3.1 or newer; Claude runs in this terminal for now."
)
BACK_TO_THE_SHELL = "Press Enter to go back to the shell."
PANE_WAIT = "Press Enter to close."
APP_RESTART = "/app restart"
APP_STOPPED = "The app stopped at once. Fix: see {log}."
STILL_IN_TMUX = "Claude is still running in tmux. Fix: run pmag chat to go back to it."
SHELL_PANE_SHARE = "35%"
CRASH_LOOP_SECONDS = 10
CRASH_SAVED = "Fix: see {log}."
CRASH_NOT_SAVED = "The details couldn't be saved. Fix: make {log} writable."
CRASHED_NOTE = "The shell crashed and opened again. {details}"
CRASH_LOOP_NOTE = "The shell crashed within {seconds} seconds of opening. {details}"
NO_SHELL_PANE = "Couldn't open the shell beside Claude ({reason}). Fix: run pmag shell."
PANEL_ACTIVITY_LINES = 5
PANEL_FRAME_COLUMNS = 4
PANEL_FRAME_ROWS = 2
MAX_SUGGESTIONS = 8
MAX_OUTPUT_LINES = 5000
# Textual's timer can take up to twice this long.
STILL_DRAG_ENDS_SECONDS = 0.5
RUN_ENV = {"PMAG_ACTOR": TERMINAL_ACTOR, "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"}
SESSION_PREFIX = "pocketmagpie"
SPECIAL_CHARACTERS = re.compile(r"[^\w@%+=:,./~-]")
ESCAPED = re.compile(r"\\(.)")
PMAG_COMMAND = re.compile(r"(?<![\w/.!-])(?:uv run )?pmag ([a-z][a-z-]*)")
SEPARATOR = re.compile(r"[;&|]+")
PUNCTUATION = re.compile(r"[();<>|&]+")
NEEDS_QUOTES = re.compile(r"^$|[\s'\"]")
ALREADY_IN_SHELL = "You're already in the pmag shell."
SENTENCE_END = re.compile(r"(?<=[.!?])\s")
QUOTES = "'\""


def _first_sentence(help_text: str) -> str:
    return SENTENCE_END.split(" ".join(help_text.split()), maxsplit=1)[0]


def _command_helps() -> dict[str, str]:
    found: dict[str, str] = {}
    for name, command in cli.command_tree().commands.items():
        if not command.hidden:
            found[name] = _first_sentence(command.short_help or command.help or "")
    return found


def _pmag_command(args: list[str]) -> list[str]:
    return [sys.executable, "-m", "pocketmagpie", *args]


@dataclass(frozen=True)
class Route:
    words: list[str] = field(default_factory=list)
    message: str = ""
    terminal: str = ""


def _shell_words(text: str) -> list[str]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


def _pmag_refusal(words: list[str], commands: dict[str, str]) -> str:
    if words[:2] == ["uv", "run"]:
        words = words[2:]
    if words[:1] != ["pmag"]:
        return ""
    if words[1:2] in ([], ["shell"]):
        return ALREADY_IN_SHELL
    typed = typed_command(words[1], commands)
    if not typed:
        return ""
    return f"Inside the shell, type /{typed} instead of !pmag {words[1]}."


def _typed_again(words: list[str]) -> str:
    return " ".join(
        shlex.quote(word) if NEEDS_QUOTES.search(word) else word for word in words
    )


def _cd_refusal(words: list[str]) -> str:
    if words[:1] != ["cd"]:
        return ""
    cut = next(
        (at for at, word in enumerate(words) if PUNCTUATION.fullmatch(word)), None
    )
    if cut is not None and SEPARATOR.fullmatch(words[cut]):
        folder = [word for word in words[1:cut] if not _is_option(word)][:1]
        fix = _typed_again(["cd", *folder])
        then = _typed_again(words[cut + 1 :])
        return f"!cd works only on its own line. Fix: !{fix}" + (
            f", then !{then}." if then else "."
        )
    if cut is None:
        return _option_refusal(words) or _spaces_in_folder_refusal(words)
    return ""


def _is_option(word: str) -> bool:
    return word.startswith("-") and word != "-"


def _folder_without_options(words: list[str]) -> str:
    return next((word for word in words[1:] if not _is_option(word)), "<folder>")


def _option_refusal(words: list[str]) -> str:
    if not any(_is_option(word) for word in words[1:]):
        return ""
    folder = _folder_without_options(words)
    return f"!cd takes only a folder. Fix: !cd {_typed_again([folder])}"


def _spaces_in_folder_refusal(words: list[str]) -> str:
    if len(words) <= 2 or words[1].startswith("-"):
        return ""
    folder = " ".join(words[1:])
    return (
        f'Folder names with spaces need quotes. Fix: !cd "{folder}", '
        "or Tab to complete it."
    )


def _terminal_refusal(text: str, commands: dict[str, str]) -> str:
    try:
        words = _shell_words(text)
    except ValueError:
        return ""
    return _pmag_refusal(words, commands) or _cd_refusal(words)


def route(line: str, commands: dict[str, str]) -> Route:
    if line.startswith("!"):
        text = line[1:].strip()
        if not text:
            return Route(message=NO_TERMINAL_COMMAND)
        refusal = _terminal_refusal(text, commands)
        return Route(message=refusal) if refusal else Route(terminal=text)
    if not line.startswith("/"):
        return Route(message=USE_A_COMMAND)
    try:
        words = shlex.split(line[1:])
    except ValueError:
        return Route(message="The quotes don't match. Fix: close the quote.")
    if not words:
        return Route(message="Type a command after the /. Fix: /help")
    name = ALIASES.get(words[0], words[0])
    if name in BUILT_INS:
        return Route([name, *words[1:]])
    if name == "shell":
        return Route(message=SHELL_NOTE)
    if name not in commands:
        return Route(message=f"/{name} is not a command. Fix: /help")
    return Route(words)


def typed_command(name: str, commands: dict[str, str]) -> str | None:
    words = route(f"/{name}", commands).words
    return words[0] if words else None


def in_shell(text: str, commands: dict[str, str]) -> str:
    def typed_here(found: re.Match[str]) -> str:
        typed = typed_command(found[1], commands)
        return f"/{typed}" if typed else found[0]

    return PMAG_COMMAND.sub(typed_here, text)


def _help_lines(commands: dict[str, str]) -> list[str]:
    listed = commands | BUILT_INS
    return [
        f"/{name}  {in_shell(text, commands)}"
        for name, text in sorted(listed.items())
        if name not in (*ALIASES, "shell")
    ]


class PathCompletion(NamedTuple):
    text: str
    choices: list[str]


def _escaped(name: str) -> str:
    return SPECIAL_CHARACTERS.sub(lambda found: "\\" + found[0], name)


def _last_word_start(line: str) -> int:
    start = 1 if line.startswith("!") else 0
    quote, escaped = "", False
    for index, character in enumerate(line):
        if escaped:
            escaped = False
        elif quote:
            quote = "" if character == quote else quote
        elif character == "\\":
            escaped = True
        elif character in QUOTES:
            quote = character
        elif character == " ":
            start = index + 1
    return start


def _completes_paths(line: str) -> bool:
    return line.startswith("!") or (line.startswith("/") and " " in line)


def _entries(folder: Path, prefix: str) -> list[Path]:
    try:
        found = [each for each in folder.iterdir() if each.name.startswith(prefix)]
    except OSError:
        return []
    show_hidden = prefix.startswith(".")
    return sorted(
        (each for each in found if show_hidden or not each.name.startswith(".")),
        key=lambda each: each.name,
    )


def _is_folder(entry: Path) -> bool:
    return os.path.isdir(entry)


def _listed(entry: Path) -> str:
    return entry.name + "/" if _is_folder(entry) else entry.name


def _here_for(prefix: str) -> str:
    return "./" if prefix.startswith("~") else ""


def _open_quote(word: str) -> str:
    quote = word[:1]
    return quote if quote and quote in QUOTES and word.count(quote) == 1 else ""


def complete_path(word: str, here: Path) -> PathCompletion:
    quote = _open_quote(word)
    typed = word[1:] if quote else ESCAPED.sub(r"\1", word)
    written = (lambda name: quote + name) if quote else _escaped
    if typed == "~":
        return PathCompletion(written("~/"), [])
    folder_text, slash, prefix = typed.rpartition("/")
    folder_text = folder_text + slash or _here_for(prefix)
    try:
        folder = here / Path(folder_text or ".").expanduser()
    except RuntimeError:
        return PathCompletion(word, [])
    found = _entries(folder, prefix)
    if not found:
        return PathCompletion(word, [])
    if len(found) == 1:
        ending = "/" if _is_folder(found[0]) else f"{quote} "
        return PathCompletion(written(folder_text + found[0].name) + ending, [])
    shared = os.path.commonprefix([each.name for each in found])
    choices = [_listed(each) for each in found[:MAX_SUGGESTIONS]]
    extra = len(found) - MAX_SUGGESTIONS
    more = [f"…and {extra} more"] if extra > 0 else []
    return PathCompletion(written(folder_text + shared), choices + more)


def _current_folder() -> Path | None:
    try:
        return Path.cwd()
    except FileNotFoundError:
        return None


def _terminal_title() -> str:
    here = _current_folder()
    if here is None:
        return f"terminal: this folder was deleted. {GO_HOME}"
    return f"terminal in {tilde(here)}"


def _terminal_shell() -> str:
    chosen = os.environ.get("SHELL", "")
    return chosen if os.access(chosen, os.X_OK) else "/bin/sh"


def _cd_failure(target: Path, error: OSError) -> str:
    shown = tilde(target)
    if isinstance(error, FileNotFoundError):
        return (
            f"There is no folder {shown}. "
            "Fix: !ls to see what is here, or Tab to complete a name."
        )
    if isinstance(error, NotADirectoryError):
        return f"{shown} is a file, not a folder. Fix: !cd to the folder it is in."
    if isinstance(error, PermissionError):
        return f"You can't open {shown}: permission denied. Fix: !cd to another folder."
    return f"Couldn't change to {shown}: {error.strerror}. Fix: !cd to another folder."


def suggestions(typed: str, commands: dict[str, str]) -> list[str]:
    if not typed.startswith("/"):
        return []
    return [
        line for line in _help_lines(commands) if line.split("  ")[0].startswith(typed)
    ][:MAX_SUGGESTIONS]


def _activity_line(activity: Activity) -> str:
    who = "Claude" if activity.actor == "claude" else "you"
    ended = activity.at.astimezone() + timedelta(seconds=activity.seconds)
    result = "done" if activity.result == "ok" else activity.result
    return f"{ended:%H:%M:%S} {who}: {activity.command} ({result})"


class Seen(NamedTuple):
    root: Path
    total: int


def _new_activity(seen: Seen | None) -> tuple[Seen | None, list[Activity]]:
    try:
        folder = active_folder()
        found = activities(folder)
    except Exception:  # noqa: BLE001
        return seen, []
    now = Seen(folder.root, len(found))
    if seen is None or seen.root != folder.root or seen.total > len(found):
        return now, []
    return now, found[seen.total :]


def _brief_line(found: Brief) -> str:
    if found == Brief():
        return "Brief: none yet. Fix: ask Claude, or /brief set --help"
    parts = [
        f"{name}: {value}"
        for name, value in (
            ("occasion", found.occasion),
            ("audience", found.audience),
            ("mood", found.mood),
            ("length", found.length),
        )
        if value
    ]
    if not parts:
        return "Brief: set. See it with /brief"
    return "Brief: " + "; ".join(parts)


def _waiting_lines(folder: Folder, found: pipeline.Status) -> list[str]:
    return [
        f"Waiting for you: {each.actor} wants to {asked_text(each)}. Run: /approve {each.id}"
        for each in found.approvals
        if each.state == "pending"
    ] + [_question_line(each.ask) for each in questions(folder) if each.state == "open"]


def _question_line(ask: str) -> str:
    stop = "" if ask.endswith((".", "?", "!")) else "."
    return f"Claude asks: {ask}{stop} Answer in the app."


def _watching_lines(folder: Folder) -> list[str]:
    return [line] if (line := watching.status_line(folder)) else []


def _health_lines(folder: Folder) -> list[Text]:
    found = health.now(folder)
    return [Text(found.line, style="red" if found.short else "")]


def _app_line(port: int) -> str:
    if chat.port_in_use(port):
        return f"App: running at http://127.0.0.1:{port}"
    return "App: not running. Fix: /app"


def _steps_line(found: pipeline.Status) -> Text:
    line = Text()
    for name, step in (found.steps | found.project).items():
        if line:
            line.append("  ")
        line.append(f"{name}: ")
        line.append(step.status, style=STATUS_STYLES.get(step.status, ""))
    return line


def _status_lines(folder: Folder, port: int) -> list[Text | str]:
    found = pipeline.status(folder)
    cut = last_revision(folder)
    return [
        tilde(folder.root) + tracks.folder_line_end(folder),
        _steps_line(found),
        f"Next: {found.next.replace('pmag ', '/', 1)}"
        if found.next
        else "Everything is up to date.",
        *_waiting_lines(folder, found),
        *_watching_lines(folder),
        *_health_lines(folder),
        _app_line(port),
        _brief_line(brief(folder)),
        f"Revision: {cut.revision}{cut.alternative}" if cut else "Revision: no cut yet",
    ]


def _recent_lines(folder: Folder) -> list[str]:
    return [_activity_line(each) for each in activities(folder)[-PANEL_ACTIVITY_LINES:]]


class Panel(NamedTuple):
    lines: list[Text | str]
    recent: list[str]


def panel_lines(port: int, commands: dict[str, str]) -> Panel:
    root = None
    try:
        root = config().active_folder
        folder = active_folder()
    except UserError as error:
        return Panel([in_shell(str(error), commands)], [])
    except Exception as error:  # noqa: BLE001
        if root and isinstance(error, PermissionError):
            return Panel([in_shell(chat.unreadable(root), commands)], [])
        return Panel([in_words(error)], [])
    try:
        return Panel(_status_lines(folder, port), _recent_lines(folder))
    except PermissionError:
        return Panel([in_shell(chat.unreadable(folder.root), commands)], [])
    except Exception as error:  # noqa: BLE001
        return Panel([tilde(folder.root), in_words(error)], [])


def _pane_finished(pane: str) -> bool:
    try:
        listed = tools.run_tmux("list-panes", "-a", "-F", "#{pane_id} #{pane_dead}")
    except UserError:
        return False
    return (pane, "0") not in (tuple(line.split()) for line in listed.splitlines())


def _as_text(line: Text | str) -> Text:
    return line if isinstance(line, Text) else Text(printable(line))


def _text(lines: Iterable[Text | str]) -> Text:
    return Text("\n").join(_as_text(line) for line in lines)


def _rows(lines: Iterable[Text | str], console: Console, width: int) -> int:
    return sum(max(1, len(_as_text(line).wrap(console, width))) for line in lines)


class Refreshed(Message):
    def __init__(
        self,
        panel: Panel,
        seen: Seen | None,
        fresh: list[Activity],
        finished: bool,
    ) -> None:
        super().__init__()
        self.panel, self.seen, self.fresh, self.finished = panel, seen, fresh, finished


class Note(Message):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.text = text


class CommandOutput(Message):
    def __init__(self, code: int | None = None) -> None:
        super().__init__()
        self.code = code


class WaitingOutput:
    def __init__(self, keep: int) -> None:
        self.lines: deque[str] = deque(maxlen=keep)
        self.skipped = 0
        self.announced = False
        self.lock = threading.Lock()

    def add(self, lines: list[str]) -> bool:
        with self.lock:
            self.skipped += max(
                0, len(self.lines) + len(lines) - (self.lines.maxlen or 0)
            )
            self.lines.extend(lines)
            first, self.announced = not self.announced, True
            return first

    def take(self) -> tuple[int, list[str]]:
        with self.lock:
            taken = (self.skipped, list(self.lines))
            self.lines.clear()
            self.skipped, self.announced = 0, False
            return taken


class Row(NamedTuple):
    line: int | None = None
    source: str = ""
    text: str = ""


def _row(strip: Strip) -> Row:
    for segment in strip:
        meta = segment.style.meta if segment.style else {}
        if "line" in meta:
            return Row(meta["line"], meta["source"], strip.text)
    return Row()


def _spaces_dropped_at_the_wrap(above: Row, below: Row) -> str:
    found = re.search(
        rf"{re.escape(above.text)}(\s*){re.escape(below.text)}", below.source
    )
    return found[1] if found else ""


def _characters_in_cells(text: str, first: int, last: float) -> str:
    kept, inside, at = "", False, 0
    for character in text:
        width = cell_len(character)
        if width:
            inside = at <= last and at + width > first
        kept += character if inside else ""
        at += width
    return kept


class Cell(NamedTuple):
    row: int
    column: int


class Dragged(NamedTuple):
    start: Cell
    end: Cell

    def columns_in(self, row: int) -> tuple[int, float] | None:
        start, end = sorted(self)
        if not start.row <= row <= end.row:
            return None
        return (
            start.column if row == start.row else 0,
            end.column if row == end.row else math.inf,
        )


class Output(RichLog):
    # Textual's own selection copies too much when a drag ends on the scrollbar or
    # outside the output, and drops the last character when it ends in another widget.
    ALLOW_SELECT = False

    def __init__(self) -> None:
        super().__init__(
            id="output",
            wrap=True,
            markup=False,
            highlight=False,
            max_lines=MAX_OUTPUT_LINES,
            min_width=0,
        )
        self.line_numbers = itertools.count()
        self.pressed: Cell | None = None
        self.dragged: Dragged | None = None

    def write_text(self, text: str) -> None:
        for each in text.split("\n"):
            line = Text(each)
            line.expand_tabs()
            meta = {"line": next(self.line_numbers), "source": line.plain}
            line.stylize(Style(meta=meta))
            self.write(line)

    @property
    def top_row(self) -> int:
        return self._start_line + self.scroll_offset.y

    def cell_under(self, event: MouseEvent) -> Cell:
        bottom = self.scrollable_content_region.height - 1
        return Cell(
            self.top_row + clamp(event.y, 0, bottom),
            self.scroll_offset.x + event.x,
        )

    def on_mount(self) -> None:
        # tmux doesn't report a release over another pane, such as Claude's.
        self.ends_when_still = self.set_interval(
            STILL_DRAG_ENDS_SECONDS, self.end_drag, pause=True
        )

    def on_mouse_down(self, event: MouseDown) -> None:
        self.pressed = self.cell_under(event)
        self.auto_scroll = False
        self.capture_mouse()

    def on_mouse_move(self, event: MouseMove) -> None:
        here = self.cell_under(event)
        # Some terminals also report moves within one cell, so a click can come with one.
        slipped = here == self.pressed and not self.dragged
        if not self.pressed or slipped:
            return
        self.dragged = Dragged(self.pressed, here)
        self.ends_when_still.reset()
        self.refresh()

    def on_mouse_up(self) -> None:
        self.end_drag()

    def end_drag(self) -> None:
        self.ends_when_still.pause()
        self.release_mouse()
        self.auto_scroll = True
        if self.dragged:
            self.app.copy_to_clipboard(self.text_in(self.dragged))
        self.pressed = self.dragged = None
        self.refresh()

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        columns = self.dragged and self.dragged.columns_in(self.top_row + y)
        if not columns:
            return strip
        first, last = (column - self.scroll_offset.x for column in columns)
        return self.highlighted(strip, first, last + 1)

    def highlighted(self, strip: Strip, start: float, stop: float) -> Strip:
        width = strip.cell_length
        cuts = [int(clamp(at, 0, width)) for at in (start, stop)]
        before, selected, after = strip.divide([*cuts, width])
        style = self.screen.get_component_rich_style("screen--selection")
        marked = Strip(Segment.apply_style(selected, post_style=style))
        return Strip.join([before, marked, after])

    def text_in(self, dragged: Dragged) -> str:
        copied: list[str] = []
        above = Row()
        for number, strip in enumerate(self.lines, self._start_line):
            columns = dragged.columns_in(number)
            if columns is None:
                continue
            row = _row(strip)
            part = _characters_in_cells(row.text, *columns)
            if row.line is not None and row.line == above.line:
                copied[-1] += _spaces_dropped_at_the_wrap(above, row) + part
            else:
                copied.append(part)
            above = row
        return "\n".join(copied)


class ShellScreen(Screen[None]):
    def _select_all_in_widget(self, widget: Widget) -> None:
        """Textual calls this on a double click, which would copy the whole panel."""


class CommandLine(Input):
    BINDINGS: ClassVar = [
        Binding("tab", "app.complete", show=False),
    ]


class ShellApp(App[str | None]):
    CSS = """
    #panel { height: auto; max-height: 50%; border: round $primary; padding: 0 1; }
    ShellApp.-beside #panel { max-height: 35%; }
    #output { height: 1fr; }
    #hints { height: auto; color: $text-muted; }
    #watching { height: auto; color: $warning; }
    #line.-terminal { border: tall $warning; }
    """
    BINDINGS: ClassVar = [
        Binding("up", "history(-1)", show=False),
        Binding("down", "history(1)", show=False),
        Binding("ctrl+c", "stop_command", show=False, priority=True),
    ]

    def __init__(
        self,
        port: int,
        mode: Mode = "manual",
        follow: str | None = None,
        note: str | None = None,
        mouse: bool = False,
    ) -> None:
        super().__init__()
        self.mouse = mouse
        self.port = port
        self.mode = mode
        self.follow = follow
        self.note = note
        self.commands = _command_helps()
        self.history: list[str] = []
        self.place = 0
        self.seen: Seen | None = None
        self.process: tools.Streaming | None = None
        self.label = ""
        self.stopping = False
        self.background: tools.Detached | None = None
        self.launching = False
        self.restarting = False
        self.app_lock = threading.Lock()
        self.exiting = False
        self.verbatim_output = False
        self.offered: tuple[str, list[str]] = ("", [])
        self.previous_folder: Path | None = None
        self.waiting = WaitingOutput(MAX_OUTPUT_LINES)
        self.said_read_only = False
        self.parts = Panel([], [])

    def get_default_screen(self) -> ShellScreen:
        return ShellScreen(id="_default")

    def compose(self) -> ComposeResult:
        yield Static(id="panel")
        yield Output()
        yield Static(id="hints")
        yield CommandLine(id="line", placeholder=IDLE_PLACEHOLDER)
        yield Static(
            self.beside_note if self.mode == "beside" else WATCHING_NOTE,
            id="watching",
        )

    def on_mount(self) -> None:
        self.seen, _ = _new_activity(None)
        loop = asyncio.get_running_loop()
        for number in (signal.SIGHUP, signal.SIGTERM):
            loop.add_signal_handler(number, self.exit, None)
        self.show_mode()
        if self.note:
            self.write(self.note)
        self.set_interval(1, self.refresh_view)
        self.refresh_view()

    def on_unmount(self) -> None:
        self.exiting = True
        try:
            if self.process:
                tools.stop_process(self.process)
        finally:
            if self.background:
                self.background.stop()

    def post_from_thread(self, message: Message) -> None:
        try:
            self.post_message(message)
        except RuntimeError:
            # A thread can still be reading after the loop has closed.
            pass

    def note_from_thread(self, text: str) -> None:
        self.post_from_thread(Note(text))

    @property
    def reading(self) -> bool:
        return self.mode == "watch"

    @property
    def claude_working(self) -> bool:
        return self.mode != "manual"

    @property
    def panel_share(self) -> int:
        return 3 if self.mode == "beside" else 2

    @property
    def beside_note(self) -> str:
        return BESIDE_NOTE_WITH_CLICK if self.mouse else BESIDE_NOTE

    @property
    def idle_placeholder(self) -> str:
        return BESIDE_PLACEHOLDER if self.mode == "beside" else IDLE_PLACEHOLDER

    def show_mode(self) -> None:
        self.set_class(self.mode == "beside", "-beside")
        self.query_one("#line", Input).placeholder = self.idle_placeholder
        self.query_one("#line").display = not self.reading
        self.query_one("#watching").display = self.claude_working
        if not self.reading:
            self.query_one("#line").focus()

    @work(thread=True, exclusive=True, group="refresh")
    def refresh_view(self) -> None:
        panel = panel_lines(self.port, self.commands)
        seen, fresh = _new_activity(self.seen)
        finished = bool(self.follow) and _pane_finished(str(self.follow))
        if not get_current_worker().is_cancelled:
            self.post_from_thread(Refreshed(panel, seen, fresh, finished))

    def on_refreshed(self, message: Refreshed) -> None:
        if not self.is_running:
            return
        self.seen = message.seen
        self.parts = message.panel
        if self.claude_working:
            for each in message.fresh:
                if self.reading or each.actor == "claude":
                    self.write(_activity_line(each), verbatim=True)
            if message.finished:
                self.follow, self.mode = None, "manual"
                self.show_mode()
                self.write("Claude has finished. You can type commands again.")
        self.show_panel()

    def on_resize(self, event: Resize) -> None:
        self.show_panel(event.size)

    def show_panel(self, size: Size | None = None) -> None:
        # Textual still delivers a refresh or a resize after the shell's widgets are gone.
        found = self.query("#panel").results(Static)
        panel = next(found, None)
        if panel is None:
            return
        size = size or self.size
        lines, recent = self.parts
        shown = [] if self.claude_working else list(recent)
        width = max(size.width - PANEL_FRAME_COLUMNS, 1)
        room = max(size.height // self.panel_share - PANEL_FRAME_ROWS, 1)
        while shown and _rows([*lines, *shown], self.console, width) > room:
            shown.pop(0)
        panel.update(_text([*lines, *shown]))

    def write(self, line: str, verbatim: bool = False) -> None:
        shown = line if verbatim else in_shell(line, self.commands)
        self.query_one(Output).write_text(printable(shown))

    def on_text_selected(self) -> None:
        text = self.screen.get_selected_text()
        # A later release, such as after dragging the scrollbar, would copy it again.
        self.screen.clear_selection()
        self.copy_to_clipboard(text or "")

    def copy_to_clipboard(self, text: str) -> None:
        if not text:
            return
        # Textual's own copy is an escape code that macOS Terminal ignores and tmux
        # drops by default.
        super().copy_to_clipboard(text)
        try:
            tools.copy_to_mac_clipboard(text)
        except UserError as error:
            self.write(str(error), verbatim=True)
        else:
            self.notify("Copied.", timeout=2)

    def on_input_changed(self, event: Input.Changed) -> None:
        value = event.value
        offered_for, choices = self.offered
        shown = choices if value == offered_for else suggestions(value, self.commands)
        self.query_one("#hints", Static).update(_text(shown))
        terminal = value.startswith("!")
        event.input.set_class(terminal, TERMINAL_CLASS)
        event.input.border_title = _terminal_title() if terminal else ""

    def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        event.input.value = ""
        if not line:
            return
        self.history.append(line)
        self.place = len(self.history)
        self.write(f"> {line}", verbatim=True)
        found = route(line, self.commands)
        if found.message:
            self.write(found.message)
        elif found.terminal:
            self.terminal(found.terminal)
        elif found.words[0] in BUILT_INS:
            self.builtin(found.words)
        else:
            self.run_command(found.words)

    def builtin(self, words: list[str]) -> None:
        name, rest = words[0], words[1:]
        if self.mode == "beside" and name in ("ai", "quit"):
            self.write(
                CLAUDE_IS_STILL_WORKING if name == "quit" else CLAUDE_IS_ON_THE_LEFT,
                verbatim=True,
            )
        elif name in ("ai", "quit") and self.process:
            self.write(
                "A command is still running. Fix: wait, or press Ctrl+C to stop it, "
                f"then /{name}."
            )
        elif name == "ai":
            self.leave_for_ai()
        elif name == "quit":
            self.exit(None)
        elif name == "clear":
            self.query_one("#output", RichLog).clear()
        elif name == "app" and rest == ["restart"]:
            self.start_app(restart=True)
        elif name == "app" and not rest:
            self.start_app()
        elif name == "app":
            self.write("/app takes only restart. Fix: /app restart")
        elif rest and rest[0] in self.commands:
            self.run_command([rest[0], "--help"], f"help {rest[0]}")
        elif rest:
            self.write(f"/{rest[0]} is not a command. Fix: /help")
        else:
            for line in [*_help_lines(self.commands), *TERMINAL_HELP]:
                self.write(line, verbatim=True)

    def leave_for_ai(self) -> None:
        if _current_folder() is None:
            self.write(f"This folder was deleted. {GO_HOME}", verbatim=True)
            return
        try:
            chat_to_join()
        except UserError as error:
            self.write(str(error))
            return
        self.exit("ai")

    def start_app(self, restart: bool = False) -> None:
        if self.background and not self.background.running():
            self.background = None
        if self.restarting:
            self.write("The app is restarting.")
            return
        if self.launching and not restart:
            self.write(f"The app is starting at http://127.0.0.1:{self.port}.")
            return
        self.launching = True
        self.restarting = restart
        self.launch_app(restart)

    @work(thread=True, group="app")
    def launch_app(self, restart: bool) -> None:
        try:
            self.launch(restart)
        except UserError as error:
            self.note_from_thread(str(error))
        except OSError as error:
            self.note_from_thread(in_words(error))
        finally:
            self.launching = False
            self.restarting = self.restarting and not restart

    def launch(self, restart: bool) -> None:
        app = None
        with self.app_lock:
            answering = not restart and chat.is_pocketmagpie(self.port)
            if not answering and not restart and self.background:
                self.note_from_thread(chat.not_answering(self.port, APP_RESTART))
                return
            if not answering:
                if restart:
                    self.stop_app()
                app = chat.start_app(
                    self.port, self.note_from_thread, "pmag shell", APP_RESTART
                )
                if app:
                    self.background = app
                    if self.exiting:
                        app.stop()
        if answering:
            self.launching = False
            self.reopen_page()
        elif app and not self.exiting:
            self.note_from_thread(f"Starting the app at http://127.0.0.1:{self.port}.")
            self.watch_app_start(app)

    def reopen_page(self) -> None:
        try:
            self.note_from_thread(chat.reopen(self.port, APP_RESTART).note)
        except UserError as error:
            self.note_from_thread(str(error))

    def stop_app(self) -> None:
        if self.background:
            self.background.stop()
            self.background = None
        if chat.stop_app(self.port):
            self.note_from_thread("Stopped the app.")

    def watch_app_start(self, app: tools.Detached) -> None:
        answer = chat.wait_for_app(app)
        if app is not self.background:
            return
        if not app.running():
            log = tilde(chat.app_log_file())
            self.note_from_thread(APP_STOPPED.format(log=log))
        elif answer and not answer.opened:
            self.note_from_thread(chat.no_browser_note(answer.url))

    def on_note(self, message: Note) -> None:
        if not self.is_running:
            return
        self.write(message.text)

    def run_command(self, args: list[str], label: str | None = None) -> None:
        label = f"/{label or args[0]}"
        self.start(_pmag_command(args), label, verbatim=cli.prints_json(args))

    def terminal(self, text: str) -> None:
        try:
            words = shlex.split(text)
        except ValueError:
            words = []
        if words[:1] == ["cd"] and len(words) <= 2:
            self.change_folder(words[1:])
            return
        self.start([_terminal_shell(), "-c", text], f"!{text}", verbatim=True)

    def change_folder(self, words: list[str]) -> None:
        if words == ["-"]:
            if self.previous_folder is None:
                self.write(NO_PREVIOUS_FOLDER, verbatim=True)
                return
            target = self.previous_folder
        else:
            target = Path(os.path.expandvars(words[0] if words else "~"))
        leaving = _current_folder()
        try:
            os.chdir(target.expanduser())
        except RuntimeError:
            self.write(f"There is no user {target.parts[0]}. {GO_HOME}", verbatim=True)
            return
        except OSError as error:
            self.write(_cd_failure(target, error), verbatim=True)
            return
        self.previous_folder = leaving
        self.write(f"Now in {tilde(Path.cwd())}.", verbatim=True)

    def start(self, command: list[str], label: str, verbatim: bool) -> None:
        if self.process:
            self.write("Wait: the last command is still running.")
            return
        try:
            self.process = tools.start_streaming(command, dict(os.environ) | RUN_ENV)
        except OSError as error:
            self.write(
                f"Couldn't start {label}: {error.strerror}. Fix: check that "
                f"{command[0]} exists and can run.",
                verbatim=True,
            )
            return
        self.verbatim_output = verbatim
        self.label, self.stopping = label, False
        line = self.query_one("#line", Input)
        line.placeholder = f"Running {label}… Ctrl+C stops it"
        self.stream(self.process)

    def action_stop_command(self) -> None:
        if self.reading:
            self.exit(None)
        elif not self.process:
            self.query_one(CommandLine).action_copy()
        elif not self.stopping:
            self.stopping = True
            self.stop_running(self.process)

    @work(thread=True, group="stop")
    def stop_running(self, process: tools.Streaming) -> None:
        tools.stop_process(process)

    @work(thread=True, group="command")
    def stream(self, process: tools.Streaming) -> None:
        code = tools.stream_lines(process, self.queue_output)
        self.post_from_thread(CommandOutput(code))

    def queue_output(self, lines: list[str]) -> None:
        if self.waiting.add(lines):
            self.post_from_thread(CommandOutput())

    def on_command_output(self, message: CommandOutput) -> None:
        if not self.is_running:
            return
        skipped, lines = self.waiting.take()
        if skipped:
            self.write(f"…{skipped} lines skipped", verbatim=True)
        for line in lines:
            quoted = line.startswith(QUOTED_INDENT)
            self.write(line, verbatim=self.verbatim_output or quoted)
        if message.code is None:
            return
        self.process = None
        self.query_one("#line", Input).placeholder = self.idle_placeholder
        if self.stopping:
            self.write(f"Stopped {self.label}.", verbatim=True)
        elif message.code:
            self.write(f"It stopped with code {message.code}.")

    def action_history(self, step: int) -> None:
        if self.reading or not self.history:
            return
        line = self.query_one("#line", Input)
        self.place = min(max(self.place + step, 0), len(self.history))
        line.value = self.history[self.place] if self.place < len(self.history) else ""
        line.cursor_position = len(line.value)

    def action_complete(self) -> None:
        line = self.query_one("#line", Input)
        if self.reading:
            return
        shown = suggestions(line.value, self.commands)
        if shown:
            line.value = shown[0].split("  ")[0] + " "
            line.cursor_position = len(line.value)
        elif _completes_paths(line.value):
            self.complete_word(line)

    def complete_word(self, line: Input) -> None:
        here = _current_folder()
        if here is None:
            self.write(f"This folder was deleted. {GO_HOME}", verbatim=True)
            return
        before, after = (
            line.value[: line.cursor_position],
            line.value[line.cursor_position :],
        )
        start = _last_word_start(before)
        found = complete_path(before[start:], here)
        completed = before[:start] + found.text
        line.value = completed + after
        line.cursor_position = len(completed)
        self.offered = (line.value, found.choices)
        self.query_one("#hints", Static).update(_text(found.choices))

    def on_key(self, event: Key) -> None:
        if not self.reading:
            return
        if not (event.is_printable or event.key == "enter"):
            return
        if not self.said_read_only:
            self.said_read_only = True
            self.write(READ_ONLY_NOTE, verbatim=True)


class AiPlan(NamedTuple):
    where: Literal["here", "split", "session"]
    tmux: list[str]


def _working_folder() -> Path:
    return _current_folder() or Path.home()


def _inside_tmux() -> bool:
    return bool(os.environ.get("TMUX"))


def _plan_ai(port: int, here: bool, folder: Path | None = None) -> AiPlan:
    pane = os.environ.get("TMUX_PANE")
    if here or not shutil.which("tmux") or (_inside_tmux() and not pane):
        return AiPlan("here", [])
    if _inside_tmux():
        split = [
            "split-window", "-h", "-b", "-l", CLAUDE_PANE_SHARE,
            "-P", "-F", "#{pane_id}",
            "-t", str(pane), "-c", str(_working_folder()),
            *_pmag_command(["chat", "--pane", "--port", str(port)]),
        ]  # fmt: skip
        return AiPlan("split", split)
    name = f"{SESSION_PREFIX}-{os.getpid()}"
    chosen = [str(folder)] if folder else []
    inner = _pmag_command(["chat", *chosen, "--port", str(port)])
    session = [
        "new-session", "-s", name, *inner,
        ";", "set-option", "-t", name, "mouse", "on",
    ]  # fmt: skip
    return AiPlan("session", session)


def describe(
    port: int, ai: bool, watch: bool, folder: Path | None = None
) -> dict[str, object]:
    plan = (
        _plan_ai(port, False, folder and folder.expanduser().resolve()) if ai else None
    )
    running = chat.running_chat() if ai else None
    return {
        "mode": "ai" if ai else "watch" if watch else "manual",
        "tmux": ["tmux", *plan.tmux] if plan and plan.tmux else None,
        "claude": chat.COMMAND if plan and plan.where == "here" else None,
        "running": running and running.model_dump(mode="json"),
    }


def _refuse_a_chat_that_cannot_start() -> None:
    root = config().active_folder
    try:
        active_folder()
    except PermissionError as error:
        if not root:
            raise
        raise UserError(chat.unreadable(root)) from error
    chat.require_claude()


def chat_to_join() -> chat.RunningChat | None:
    running = chat.running_chat()
    if running and not running.pane:
        raise UserError(chat.busy_words(running))
    if not running:
        _refuse_a_chat_that_cannot_start()
    return running


def _join(running: chat.RunningChat) -> int:
    pane = str(running.pane)
    if _inside_tmux():
        tools.run_tmux("switch-client", "-t", pane)
        tools.run_tmux("select-pane", "-t", pane)
        return 0
    return tools.run_attached(
        ["tmux", "attach-session", "-t", pane], _working_folder(), dict(os.environ)
    )


def _left_in_tmux() -> str | None:
    running = chat.running_chat()
    if _inside_tmux() or not running or running.page:
        return None
    return STILL_IN_TMUX


def _alone_in_its_window(pane: str) -> bool:
    return tools.run_tmux("display-message", "-p", "-t", pane, "#{window_panes}") == "1"


def bring_back_the_shell(port: int) -> None:
    running = chat.running_chat()
    if not (running and running.pane):
        return
    pane = running.pane
    try:
        if _in_own_session(pane) and _alone_in_its_window(pane):
            tools.run_tmux(
                "split-window", "-h", "-d", "-l", SHELL_PANE_SHARE,
                "-t", pane, "-c", str(_working_folder()),
                *_pmag_command(["shell", "--follow", pane, "--port", str(port)]),
            )  # fmt: skip
    except UserError as error:
        chat.say(NO_SHELL_PANE.format(reason=str(error).removeprefix("tmux failed: ")))


def _split(plan: AiPlan) -> str | None:
    try:
        return tools.run_tmux(*plan.tmux)
    except UserError as error:
        reason = str(error).removeprefix("tmux failed: ")
        chat.say(SPLIT_REFUSED.format(reason=reason))
        return None


def _run_claude_in_place(plan: AiPlan, port: int, here: bool, wait: str | None) -> int:
    if plan.where == "session":
        return tools.run_attached(
            ["tmux", *plan.tmux], _working_folder(), dict(os.environ)
        )
    if not here and plan.where == "here":
        chat.say(NO_TMUX_NOTE)
    try:
        return chat.start(port, wait)
    finally:
        talk.say_what_was_not_read()


class AiRun(NamedTuple):
    code: int = 0
    pane: str | None = None
    note: str | None = None


def _start_claude(
    port: int, here: bool, wait: str | None, folder: Path | None
) -> AiRun:
    running = chat_to_join()
    if running:
        return AiRun(_join(running), note=_left_in_tmux())
    installed = chat.install_kit()
    plan = _plan_ai(port, here, folder)
    kit_note = chat.removed_note(installed.yours_removed)
    if plan.where == "split" and (pane := _split(plan)):
        return AiRun(pane=pane, note=kit_note)
    chat.say(kit_note)
    return AiRun(_run_claude_in_place(plan, port, here, wait), note=_left_in_tmux())


def _chat_is_running_on(given: Path | None) -> bool:
    running = chat.running_chat()
    if not running:
        return False
    if running.page:
        raise UserError(chat.PAGE_WORKING)
    active = config().active_folder
    if given and given.expanduser().resolve() != active:
        where = tilde(active) if active else "another folder"
        raise UserError(
            f"A chat is already running on {where}. "
            f"Fix: quit it first, then run pmag chat {tilde(given)}."
        )
    return True


def _folder_to_work_on(given: Path | None, pane: bool) -> Path | None:
    if _chat_is_running_on(given):
        return None
    chat.require_claude()
    return _chosen_folder(given, ask=not pane)


def _chosen_folder(given: Path | None, ask: bool) -> Path | None:
    if given:
        return chat.open_and_announce(given)
    if ask and chat.at_a_terminal():
        return chat.open_and_announce(chat.ask_for_folder())
    return None


def start_ai(
    port: int, here: bool = False, pane: bool = False, folder: Path | None = None
) -> int:
    try:
        working = _folder_to_work_on(folder, pane)
    except chat.NothingStarted:
        return 0
    bring_back_the_shell(port)
    run = _start_claude(port, here or pane, PANE_WAIT if pane else None, working)
    if run.pane:
        return open_shell(port, "beside", run.pane, note=run.note)
    chat.say(run.note)
    return run.code


def start_shell(port: int, mode: Mode = "manual", folder: Path | None = None) -> int:
    try:
        if mode == "manual" and not _chat_is_running_on(folder):
            _chosen_folder(folder, ask=True)
    except chat.NothingStarted:
        return 0
    return open_shell(port, mode)


def _in_own_session(pane: str | None = None) -> bool:
    target = ["-t", pane] if pane else []
    try:
        name = tools.run_tmux("display-message", "-p", *target, "#{session_name}")
    except UserError:
        return False
    return name.startswith(f"{SESSION_PREFIX}-")


def shell_log_file() -> Path:
    return Path.home() / ".pocketmagpie/shell.log"


def _log_crash(error: BaseException) -> bool:
    log = shell_log_file()
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    trace = "".join(traceback.format_exception(error))
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as file:
            file.write(f"{stamp}\n{trace}\n")
    except OSError:
        return False
    return True


def open_shell(
    port: int, mode: Mode = "manual", follow: str | None = None, note: str | None = None
) -> int:
    while True:
        shown = ShellApp(
            port, mode, follow, note=note, mouse=mode == "beside" and _in_own_session()
        )
        opened = time.monotonic()
        answer = shown.run()
        # Textual keeps the error of a crash here; run() only returns None for it.
        if crash := shown._exception:
            saved = _log_crash(crash)
            details = (CRASH_SAVED if saved else CRASH_NOT_SAVED).format(
                log=tilde(shell_log_file())
            )
            if time.monotonic() - opened < CRASH_LOOP_SECONDS:
                chat.say(
                    CRASH_LOOP_NOTE.format(seconds=CRASH_LOOP_SECONDS, details=details)
                )
                return 1
            note = CRASHED_NOTE.format(details=details)
            continue
        if answer != "ai":
            return 0
        try:
            run = _start_claude(port, False, BACK_TO_THE_SHELL, config().active_folder)
        except UserError as error:
            mode, follow, note = "manual", None, str(error)
            continue
        mode = "beside" if run.pane else "manual"
        follow, note = run.pane, run.note
