import os
import shlex
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal

import typer.main
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.events import Key
from textual.widgets import Input, RichLog, Static
from textual.worker import get_current_worker

from pocketmagpie import chat, cli, pipeline, tools
from pocketmagpie.assemble import last_revision
from pocketmagpie.notes import brief
from pocketmagpie.state import (
    Activity,
    Brief,
    UserError,
    active_folder,
    activities,
    one_line,
    printable,
    refuse_claude,
    tilde,
)

Mode = Literal["manual", "watch"]

NOT_FROM_SHELL = {
    "chat": "That command talks to Claude. Use /ai.",
    "app": "Use /app to start the app.",
    "shell": "You are in the shell. Run pmag shell --watch in another terminal.",
}
BUILT_INS = {
    "ai": "Talk to Claude, with this view beside it.",
    "chat": "Same as /ai.",
    "app": "Start the app in the background. It stops when you quit.",
    "help": "List the commands, or show the help of one: /help <command>.",
    "clear": "Clear the output.",
    "quit": "Close the shell.",
}
USE_A_COMMAND = "Use a /command, or /ai to talk to Claude."
WATCHING_NOTE = "Claude is working. This panel is read only. Ctrl+Q closes it."
PANEL_ACTIVITY_LINES = 5
MAX_SUGGESTIONS = 8
RUN_ENV = {"PMAG_ACTOR": "you-terminal", "PYTHONUNBUFFERED": "1", "NO_COLOR": "1"}
SESSION_PREFIX = "pocketmagpie"


def refuse_claude_session() -> None:
    refuse_claude(
        "Claude can't open the shell. Fix: ask the user to run pmag in their own terminal."
    )


def command_helps() -> dict[str, str]:
    found: dict[str, str] = {}
    tree = typer.main.get_command(cli.app)
    for name, command in tree.commands.items():  # type: ignore[attr-defined]
        if not command.hidden:
            text = (command.short_help or command.help or "").strip()
            found[name] = text.splitlines()[0] if text else ""
    return found


def pmag_command(args: list[str]) -> list[str]:
    return [sys.executable, "-m", "pocketmagpie", *args]


@dataclass(frozen=True)
class Route:
    kind: Literal["say", "builtin", "run"]
    words: list[str]
    message: str = ""


def route(line: str, commands: dict[str, str]) -> Route:
    if not line.startswith("/"):
        return Route("say", [], USE_A_COMMAND)
    try:
        words = shlex.split(line[1:])
    except ValueError:
        return Route("say", [], "The quotes don't match. Fix: close the quote.")
    if not words:
        return Route("say", [], "Type a command after the /. Fix: /help")
    name = words[0]
    if name in BUILT_INS:
        return Route("builtin", words)
    if name in NOT_FROM_SHELL:
        return Route("say", [], NOT_FROM_SHELL[name])
    if name not in commands:
        return Route("say", [], f"/{name} is not a command. Fix: /help")
    return Route("run", words)


def _listed(commands: dict[str, str]) -> dict[str, str]:
    runnable = {n: t for n, t in commands.items() if n not in NOT_FROM_SHELL}
    return BUILT_INS | runnable


def help_lines(commands: dict[str, str]) -> list[str]:
    return [f"/{name}  {text}" for name, text in sorted(_listed(commands).items())]


def suggestions(typed: str, commands: dict[str, str]) -> list[str]:
    if not typed.startswith("/") or " " in typed:
        return []
    return [line for line in help_lines(commands) if line.startswith(typed)][
        :MAX_SUGGESTIONS
    ]


def who(name: str) -> str:
    return "Claude" if name == "claude" else "you"


def activity_line(activity: Activity) -> str:
    return (
        f"{activity.at.astimezone():%H:%M:%S} {who(activity.actor)}: "
        f"{activity.command} ({activity.result})"
    )


def new_activity(seen: int | None) -> tuple[int, list[str]]:
    try:
        found = activities(active_folder())
    except Exception:  # noqa: BLE001
        return seen or 0, []
    if seen is None or seen > len(found):
        return len(found), []
    return len(found), [activity_line(each) for each in found[seen:]]


def brief_line(found: Brief) -> str:
    if found == Brief():
        return "Brief: none yet. Fix: ask Claude, or pmag brief set --help"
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
    return "Brief: " + ("; ".join(parts) or "set")


def panel_lines(port: int) -> list[str]:
    try:
        folder = active_folder()
    except UserError:
        return ["No folder is open. Fix: /open <path>"]
    except Exception as error:  # noqa: BLE001
        return [one_line(error)]
    try:
        found = pipeline.status(folder)
        everything = found.steps | found.project
        cut = last_revision(folder)
        waiting = [each for each in found.approvals if each.state == "pending"]
        recent = activities(folder)[-PANEL_ACTIVITY_LINES:]
        running = chat.port_in_use(port)
        lines = [
            tilde(folder.root),
            "  ".join(f"{name}: {step.status}" for name, step in everything.items()),
            f"Next: {found.next}" if found.next else "Everything is up to date.",
            brief_line(brief(folder)),
            f"Revision: {cut.revision}{cut.alternative}"
            if cut
            else "Revision: no cut yet",
        ]
    except Exception as error:  # noqa: BLE001
        return [tilde(folder.root), one_line(error)]
    lines += [
        f"Waiting for you: {each.actor} wants to {each.command}. Run: /approve {each.id}"
        for each in waiting
    ]
    lines.append(
        f"App: running at http://127.0.0.1:{port}"
        if running
        else "App: not running. Fix: /app"
    )
    return lines + [activity_line(each) for each in recent]


def pane_exists(pane: str) -> bool:
    try:
        return pane in tools.run_tmux("list-panes", "-a", "-F", "#{pane_id}").split()
    except UserError:
        return False


class ShellApp(App[str | None]):
    CSS = """
    #panel { height: auto; border: round $primary; padding: 0 1; }
    #output { height: 1fr; }
    #hints { height: auto; color: $text-muted; }
    #watching { height: 1; color: $warning; }
    """
    BINDINGS: ClassVar = [
        Binding("up", "history(-1)", show=False),
        Binding("down", "history(1)", show=False),
        Binding("tab", "complete", show=False, priority=True),
    ]

    def __init__(
        self, port: int, mode: Mode = "manual", follow: str | None = None
    ) -> None:
        super().__init__()
        self.port = port
        self.mode = mode
        self.follow = follow
        self.commands = command_helps()
        self.history: list[str] = []
        self.place = 0
        self.seen: int | None = None
        self.running = False
        self.background: tools.Detached | None = None

    def compose(self) -> ComposeResult:
        yield Static(id="panel")
        yield RichLog(id="output", wrap=True, markup=False, highlight=False)
        yield Static(id="hints")
        yield Input(id="line", placeholder="/command, /help, or /ai")
        yield Static(WATCHING_NOTE, id="watching")

    def on_mount(self) -> None:
        self.seen, _ = new_activity(None)
        self.show_mode()
        self.set_interval(1, self.refresh_view)
        self.refresh_view()

    def on_unmount(self) -> None:
        if self.background:
            self.background.stop()

    def show_mode(self) -> None:
        reading = self.mode == "watch"
        self.query_one("#line").display = not reading
        self.query_one("#watching").display = reading
        if not reading:
            self.query_one("#line").focus()

    @work(thread=True, exclusive=True, group="refresh")
    def refresh_view(self) -> None:
        lines = panel_lines(self.port)
        seen, fresh = new_activity(self.seen)
        finished = bool(self.follow) and not pane_exists(str(self.follow))
        if not get_current_worker().is_cancelled:
            self.call_from_thread(self.show, lines, seen, fresh, finished)

    def show(
        self, lines: list[str], seen: int, fresh: list[str], finished: bool
    ) -> None:
        self.query_one("#panel", Static).update(Text("\n".join(lines)))
        self.seen = seen
        if self.mode == "watch":
            for line in fresh:
                self.write(line)
        if finished and self.mode == "watch":
            self.follow, self.mode = None, "manual"
            self.show_mode()
            self.write("Claude has finished. You can type commands again.")

    def write(self, line: str) -> None:
        self.query_one("#output", RichLog).write(Text(printable(line)))

    def on_input_changed(self, event: Input.Changed) -> None:
        shown = suggestions(event.value, self.commands)
        self.query_one("#hints", Static).update(Text("\n".join(shown)))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        event.input.value = ""
        if not line:
            return
        self.history.append(line)
        self.place = len(self.history)
        self.write(f"> {line}")
        self.act(route(line, self.commands))

    def act(self, found: Route) -> None:
        if found.kind == "say":
            self.write(found.message)
        elif found.kind == "run":
            self.run_command(found.words)
        else:
            self.builtin(found.words)

    def builtin(self, words: list[str]) -> None:
        name, rest = words[0], words[1:]
        if name in ("ai", "chat"):
            self.exit("ai")
        elif name == "quit":
            self.exit(None)
        elif name == "clear":
            self.query_one("#output", RichLog).clear()
        elif name == "app":
            self.start_app()
        elif rest and rest[0] in self.commands:
            self.run_command([rest[0], "--help"])
        elif rest:
            self.write(f"/{rest[0]} is not a command. Fix: /help")
        else:
            for line in help_lines(self.commands):
                self.write(line)

    def start_app(self) -> None:
        address = f"http://127.0.0.1:{self.port}"
        if self.background or chat.port_in_use(self.port):
            self.write(f"The app may already be running at {address}.")
            return
        self.background = tools.Detached(
            pmag_command(["app", "--port", str(self.port)])
        )
        self.write(f"Starting the app at {address}.")

    def run_command(self, args: list[str]) -> None:
        if self.running:
            self.write("Wait: the last command is still running.")
            return
        self.running = True
        self.stream(args)

    @work(thread=True, group="command")
    def stream(self, args: list[str]) -> None:
        env = dict(os.environ) | RUN_ENV
        code = 1
        try:
            code = tools.run_streaming(
                pmag_command(args),
                env,
                lambda line: self.call_from_thread(self.write, line),
            )
        finally:
            self.call_from_thread(self.finish, code)

    def finish(self, code: int) -> None:
        self.running = False
        if code:
            self.write(f"It stopped with code {code}.")

    def action_history(self, step: int) -> None:
        if self.mode != "manual" or not self.history:
            return
        line = self.query_one("#line", Input)
        self.place = min(max(self.place + step, 0), len(self.history))
        line.value = self.history[self.place] if self.place < len(self.history) else ""
        line.cursor_position = len(line.value)

    def action_complete(self) -> None:
        line = self.query_one("#line", Input)
        shown = suggestions(line.value, self.commands)
        if self.mode == "manual" and shown:
            line.value = shown[0].split("  ")[0] + " "
            line.cursor_position = len(line.value)

    def on_key(self, event: Key) -> None:
        if self.mode == "watch" and event.key == "ctrl+c":
            self.exit(None)


def has_tmux() -> bool:
    return shutil.which("tmux") is not None


def inside_tmux() -> bool:
    return bool(os.environ.get("TMUX"))


def claude_pane_command(port: int) -> list[str]:
    return pmag_command(["chat", "--here", "--port", str(port)])


def split_command(port: int, folder: Path, pane: str) -> list[str]:
    return [
        "tmux", "split-window", "-h", "-b", "-d", "-P", "-F", "#{pane_id}",
        "-t", pane, "-c", str(folder), *claude_pane_command(port),
    ]  # fmt: skip


def session_command(port: int) -> list[str]:
    name = f"{SESSION_PREFIX}-{os.getpid()}"
    return [
        "tmux",
        "new-session",
        "-s",
        name,
        *pmag_command(["chat", "--port", str(port)]),
    ]


def watch_hint() -> str:
    return (
        "To watch what Claude does, run pmag shell --watch in a second terminal. "
        "just setup installs tmux, which does this for you."
    )


def ai_plan(port: int, ai: bool, watch: bool) -> dict[str, object]:
    plan: dict[str, object] = {
        "mode": "ai" if ai else "watch" if watch else "manual",
        "tmux": None,
        "claude": None,
    }
    if not ai:
        return plan
    if not has_tmux():
        plan["claude"] = chat.COMMAND
    elif inside_tmux():
        pane = os.environ.get("TMUX_PANE", "")
        plan["tmux"] = split_command(port, Path.cwd(), pane)
    else:
        plan["tmux"] = session_command(port)
    return plan


def split_off_claude(port: int) -> str:
    command = split_command(port, Path.cwd(), os.environ.get("TMUX_PANE", ""))
    return tools.run_tmux(*command[1:])


def start_ai(port: int, here: bool = False) -> int:
    if here:
        return chat.start(port)
    if not has_tmux():
        print(watch_hint(), flush=True)
        return chat.start(port)
    if inside_tmux():
        return open_shell(port, "watch", split_off_claude(port))
    return tools.run_attached(session_command(port), Path.cwd(), dict(os.environ))


def open_shell(port: int, mode: Mode = "manual", follow: str | None = None) -> int:
    while ShellApp(port, mode, follow).run() == "ai":
        chat.install_kit()
        if has_tmux() and inside_tmux():
            mode, follow = "watch", split_off_claude(port)
        else:
            start_ai(port)
            mode, follow = "manual", None
    return 0


def run_shell(port: int, ai: bool, watch: bool) -> int:
    if ai:
        chat.install_kit()
        return start_ai(port)
    return open_shell(port, "watch" if watch else "manual")
