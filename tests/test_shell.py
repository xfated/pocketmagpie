import asyncio
import fcntl
import itertools
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest
from textual.events import Key, MouseDown, MouseMove, MouseUp
from textual.widgets import Input, RichLog, Static
from typer.testing import CliRunner

from pocketmagpie import chat, cli, health, pipeline, shell, tools
from pocketmagpie.cli import app
from pocketmagpie.health import Health
from pocketmagpie.notes import set_brief
from pocketmagpie.state import (
    Activity,
    StepStatus,
    UserError,
    activities,
    config,
    open_folder,
    recorded,
)

PORT = 4747
COMMANDS = {"open": "", "scan": ""}
ECHO = [
    sys.executable,
    "-c",
    "import os, sys; print(sys.argv[1:], os.environ['PMAG_ACTOR'], repr(sys.stdin.read()));"
    + "print('to stderr', file=sys.stderr)",
]
SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
HOLDS_A_GRANDCHILD = [
    sys.executable,
    "-c",
    (
        "import subprocess\n"
        "with subprocess.Popen(['sleep', '60']) as child:\n"
        "    print(child.pid, flush=True)\n"
        "    try:\n"
        "        child.wait()\n"
        "    except KeyboardInterrupt:\n"
        "        child.kill()\n"
    ),
]
ESCAPE = "\x1b]52;c;AAAA\x07"


@pytest.fixture
def copied():
    return []


@pytest.fixture(autouse=True)
def nothing_real_is_reached(monkeypatch, copied):
    def no_tmux(*args):
        raise UserError("tmux failed: no server")

    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: False)
    monkeypatch.setattr(chat, "hung_app", lambda port: False)
    monkeypatch.setattr(tools, "run_tmux", no_tmux)
    monkeypatch.setattr(tools, "copy_to_mac_clipboard", copied.append)


@pytest.fixture
def trip(tmp_path):
    root = tmp_path / "Trip"
    root.mkdir()
    return open_folder(root)


def output_text(shown):
    return "\n".join(strip.text for strip in shown.query_one("#output", RichLog).lines)


def panel_text(shown):
    return str(shown.query_one("#panel", Static).render())


async def until(pilot, condition):
    for _ in range(100):
        await pilot.pause(0.05)
        if condition():
            return
    raise AssertionError("it did not happen")


def drive(script, *args, size=(100, 40)):
    shown = shell.ShellApp(*args)

    async def run():
        async with shown.run_test(size=size) as pilot:
            await script(pilot, shown)

    # Playwright's sync API in test_server.py keeps its event loop marked as running in this
    # thread for the whole session, so asyncio.run refuses to start until it is set aside.
    paused = asyncio.events._get_running_loop()
    asyncio.events._set_running_loop(None)
    try:
        asyncio.run(run())
    finally:
        asyncio.events._set_running_loop(paused)
    return shown


async def submit(pilot, shown, line):
    shown.query_one(Input).value = line
    await pilot.press("enter")


def test_the_panel_says_no_folder_is_open_and_the_fix():
    assert shell.panel_lines(PORT, COMMANDS) == shell.Panel(
        ["No folder is open. Fix: /open <path>"], []
    )


def test_the_panel_says_when_the_open_folder_is_gone(trip):
    trip.root.rmdir()
    says = (
        f"{trip.root} is not a folder. Fix: connect the drive it is on, or choose "
        "another folder with: /open <path>"
    )
    assert shell.panel_lines(PORT, COMMANDS) == shell.Panel([says], [])


@pytest.mark.parametrize("where", ["_status_lines", "active_folder"])
def test_the_panel_says_when_the_open_folder_cannot_be_read(trip, monkeypatch, where):
    def refused(*args):
        raise PermissionError(13, "Permission denied", str(trip.root))

    monkeypatch.setattr(shell, where, refused)
    says = (
        f"You can't read {trip.root}: permission denied. Fix: give yourself access "
        "to it, or /open another folder."
    )
    assert shell.panel_lines(PORT, COMMANDS).lines == [says]


def test_the_watching_note_fits_beside_claude_in_a_120_column_window(trip):
    claude_share = int(shell.CLAUDE_PANE_SHARE.rstrip("%")) / 100
    beside_claude = 120 - round(120 * claude_share) - 1

    async def script(pilot, shown):
        note = shown.query_one("#watching")
        assert note.region.width >= len(shell.WATCHING_NOTE)

    drive(script, PORT, "watch", size=(beside_claude, 24))


def test_a_refresh_that_arrives_after_the_shell_closed_is_dropped(trip):
    shown = drive(lambda pilot, shown: asyncio.sleep(0), PORT)
    late = shell.Refreshed(shell.Panel(["late"], []), None, [], False)
    shown.on_refreshed(late)
    shown.on_resize(shell.Resize(shell.Size(80, 24), shell.Size(80, 24)))


def test_the_note_beside_claude_fits_in_a_120_column_window(trip):
    claude_share = int(shell.CLAUDE_PANE_SHARE.rstrip("%")) / 100
    beside_claude = 120 - round(120 * claude_share) - 1

    async def script(pilot, shown):
        await pilot.pause(0.2)
        note = shown.query_one("#watching")
        assert shown.screen.region.contains_region(note.region)
        assert note.region.height >= 2
        assert str(note.render()) == shell.BESIDE_NOTE
        assert shown.query_one("#line").region.height > 0

    drive(script, PORT, "beside", "%7", size=(beside_claude, 24))


def test_the_panel_shows_the_folder_next_step_brief_and_app(trip):
    text = "\n".join(map(str, shell.panel_lines(PORT, COMMANDS).lines))
    assert "Trip" in text
    assert "scan: missing" in text
    assert "Next: /scan" in text
    assert "Brief: none yet" in text
    assert "Revision: no cut yet" in text
    assert "App: not running" in text


def test_the_panel_shows_how_far_the_clip_watching_is_while_it_runs(trip):
    queue = {
        "started": "2026-12-20T10:00:00+00:00",
        "finished": None,
        "total": 40,
        "done": 12,
        "current": "c013",
        "failed": {},
    }
    trip.state.mkdir(exist_ok=True)
    (trip.state / "watch-queue.json").write_text(json.dumps(queue))
    before = shell.panel_lines(PORT, COMMANDS).lines
    with open(trip.state / "watch-queue.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        lines = shell.panel_lines(PORT, COMMANDS).lines
    assert "Watching clips: 12 of 40 (c013 now)" in lines
    assert not [line for line in before if "Watching clips" in str(line)]


def test_the_panel_shows_the_memory_line_in_red_at_warn_and_critical(trip, monkeypatch):
    def lines(pressure):
        monkeypatch.setattr(
            health,
            "read",
            lambda: Health.unknown().model_copy(
                update={"pressure": pressure, "swap_used_gb": 1.2}
            ),
        )
        health._last = None
        return [
            line
            for line in shell.panel_lines(PORT, COMMANDS).lines
            if "memory" in str(line)
        ]

    [fine] = lines("normal")
    assert (str(fine), fine.style) == ("Mac: memory normal, swap 1.2 GB", "")
    [short] = lines("warn")
    assert (str(short), str(short.style)) == ("Mac: memory warn, swap 1.2 GB", "red")


def test_the_panel_names_who_ran_each_command(trip, monkeypatch):
    with recorded("scan"):
        pass
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    with recorded("status"):
        pass
    _, recent = shell.panel_lines(PORT, COMMANDS)
    assert any(" you: scan (done)" in line for line in recent)
    assert any(" Claude: status (done)" in line for line in recent)


def test_the_panel_says_a_failed_status_in_words(trip, monkeypatch):
    def broken(folder, port):
        raise OSError("disk gone")

    monkeypatch.setattr(shell, "_status_lines", broken)
    assert shell.panel_lines(PORT, COMMANDS).lines[-1] == "failed: disk gone"


@pytest.mark.parametrize("where", ["folder name", "command"])
def test_the_panel_shows_control_codes_as_text(tmp_path, where):
    root = tmp_path / (f"Trip{ESCAPE}" if where == "folder name" else "Trip")
    root.mkdir()
    open_folder(root)
    if where == "command":
        with recorded(f"scan {ESCAPE}"):
            pass

    async def script(pilot, shown):
        await until(pilot, lambda: "Trip" in panel_text(shown))
        assert "\x1b" not in panel_text(shown)
        assert "\\x1b]52" in panel_text(shown)

    drive(script, PORT)


@pytest.mark.parametrize(
    ("line", "words", "says"),
    [
        ("hello", [], "Use a /command, !command"),
        ("!", [], "Type a terminal command"),
        ("/", [], "Type a command"),
        ("/scan", ["scan"], ""),
        ("/set --fps 30", ["set", "--fps", "30"], ""),
        ('/comment "a b" --at 3', ["comment", "a b", "--at", "3"], ""),
        ("/nothing", [], "not a command"),
        ("/app", ["app"], ""),
        ("/shell", [], "pmag shell --watch"),
        ("/set 'x", [], "quotes"),
    ],
)
def test_a_line_is_routed(line, words, says):
    found = shell.route(line, {"scan": "", "set": "", "comment": ""})
    assert found.words == words
    assert says in found.message


def test_typed_command_names_what_to_type_in_the_shell():
    assert shell.typed_command("chat", {"chat": ""}) == "ai"
    assert shell.typed_command("scan", {"scan": ""}) == "scan"
    assert shell.typed_command("nothing", {}) is None


@pytest.mark.parametrize(
    ("line", "folder"),
    [
        ("!cd -P foo", "foo"),
        ("!cd -L foo", "foo"),
        ("!cd -- foo", "foo"),
        ("!cd -P", "<folder>"),
    ],
)
def test_cd_with_an_option_is_refused_because_it_would_do_nothing(line, folder):
    says = f"!cd takes only a folder. Fix: !cd {folder}"
    assert shell.route(line, {}) == shell.Route(message=says)


def test_cd_to_the_previous_folder_is_not_an_option():
    assert shell.route("!cd -", {}) == shell.Route(terminal="cd -")


@pytest.mark.parametrize(
    ("line", "says"),
    [
        ("!pmag scan --json", "Inside the shell, type /scan instead of !pmag scan."),
        ("!uv run pmag chat", "Inside the shell, type /ai instead of !pmag chat."),
        ("!pmag", "You're already in the pmag shell."),
        ("!pmag shell --watch", "You're already in the pmag shell."),
        (
            "!cd sub && ls -l",
            "!cd works only on its own line. Fix: !cd sub, then !ls -l.",
        ),
        (
            "!cd -P foo; ls",
            "!cd works only on its own line. Fix: !cd foo, then !ls.",
        ),
        ("!cd sub;ls", "!cd works only on its own line. Fix: !cd sub, then !ls."),
        ("!cd; ls", "!cd works only on its own line. Fix: !cd, then !ls."),
        ("!cd ~/x | cat", "!cd works only on its own line. Fix: !cd ~/x, then !cat."),
        ("!cd ~/x ; ls", "!cd works only on its own line. Fix: !cd ~/x, then !ls."),
        (
            "!cd my folder",
            (
                'Folder names with spaces need quotes. Fix: !cd "my folder", '
                "or Tab to complete it."
            ),
        ),
    ],
)
def test_a_terminal_line_that_cannot_work_in_the_shell_is_refused(line, says):
    assert shell.route(line, {"scan": "", "chat": ""}) == shell.Route(message=says)


@pytest.mark.parametrize(
    "line", ["!pmag --version", "!ls pmag scan", '!cd "my folder"', "!echo a && echo b"]
)
def test_other_terminal_lines_run(line):
    assert shell.route(line, {"scan": ""}).terminal == line[1:]


def test_chat_is_another_name_for_ai_and_is_listed_once():
    commands = {"chat": "", "app": "", "shell": "", "scan": ""}
    assert shell.route("/chat", commands).words == ["ai"]
    listed = [line.split("  ")[0] for line in shell.suggestions("/", commands)]
    assert listed == [
        "/ai",
        "/app",
        "/app restart",
        "/clear",
        "/help",
        "/quit",
        "/scan",
    ]


def test_a_space_after_app_suggests_restart_and_tab_completes_it():
    shown = shell.suggestions("/app ", {"app": ""})
    assert [line.split("  ")[0] for line in shown] == ["/app restart"]
    assert shell.suggestions("/app re", {"app": ""}) == shown
    assert shell.suggestions("/app x", {"app": ""}) == []


def test_a_slash_suggests_the_commands_with_their_help():
    found = shell.suggestions("/sc", {"scan": "Index the files.", "set": "Change."})
    assert found == ["/scan  Index the files."]
    assert shell.suggestions("scan", {"scan": ""}) == []
    assert shell.suggestions("/scan now", {"scan": ""}) == []


def send_keys_without_waiting(shown, keys):
    for key, character in keys:
        shown._driver.send_message(Key(key, character))


def test_tab_completes_what_was_typed_just_before_it():
    async def script(pilot, shown):
        typed = [("slash", "/"), ("s", "s"), ("c", "c"), ("tab", None)]
        send_keys_without_waiting(shown, typed)
        await until(pilot, lambda: shown.query_one(Input).value == "/scan ")

    drive(script, PORT)


def test_next_steps_in_the_shell_read_as_slash_commands():
    commands = {"scan": "", "song": "", "pitch": "", "shell": "", "chat": ""}
    assert shell.in_shell("Fix: pmag song <file>", commands) == "Fix: /song <file>"
    assert shell.in_shell("then: uv run pmag scan", commands) == "then: /scan"
    assert shell.in_shell("Run pmag chat, then pmag scan", commands) == (
        "Run /ai, then /scan"
    )
    unchanged = (
        "pmag shell --watch, pmag --help, pmag nothing, xpmag, ~/bin/pmag scan "
        "or !pmag scan"
    )
    assert shell.in_shell(unchanged, commands) == unchanged


def test_help_gives_each_command_its_whole_first_sentence():
    wrapped = "Joins\n    wrapped lines. Then stops."
    assert shell._first_sentence(wrapped) == "Joins wrapped lines."


@pytest.mark.parametrize(
    ("args", "json"),
    [(["notes", "--json"], True), (["notes", "--", "--json"], False),
     (["notes", "--json", "--help"], False)],
)  # fmt: skip
def test_the_shell_reads_json_output_as_the_cli_decides_it(args, json):
    assert cli.prints_json(args) is json


def test_help_and_hints_in_the_shell_name_slash_commands():
    commands = {"sounds": "Effects to use with `pmag build`.", "build": "Make it."}
    assert "/sounds  Effects to use with `/build`." in shell._help_lines(commands)


def fake_pmag(monkeypatch, command=None):
    real = tools.start_streaming
    monkeypatch.setattr(
        tools,
        "start_streaming",
        lambda args, env: real(command or [*ECHO, *args[3:]], env),
    )


def test_a_command_streams_into_the_output_with_you_as_actor_and_no_input(
    trip, monkeypatch
):
    fake_pmag(monkeypatch)
    monkeypatch.setenv("PMAG_ACTOR", "claude")

    async def script(pilot, shown):
        await submit(pilot, shown, "/status --json 'a b'")
        await until(
            pilot, lambda: not shown.process and "to stderr" in output_text(shown)
        )
        assert "['status', '--json', 'a b'] you-terminal ''" in output_text(shown)
        assert "Trip" in panel_text(shown)

    drive(script, PORT)


@pytest.mark.parametrize(
    ("typed", "shown"),
    [("/notes", "Fix: /scan"), ("/notes --json", "Fix: pmag scan"),
     ("/notes 'like pmag scan'", "> /notes 'like pmag scan'")],
)  # fmt: skip
def test_the_shell_names_slash_commands_but_keeps_json_and_what_was_typed(
    trip, monkeypatch, typed, shown
):
    fake_pmag(monkeypatch, [sys.executable, "-c", "print('Fix: pmag scan')"])

    async def script(pilot, app):
        await submit(pilot, app, typed)
        await until(pilot, lambda: shown in output_text(app))

    drive(script, PORT)


@pytest.mark.parametrize("leaving", ["/quit", "/ai"])
def test_leaving_waits_while_a_command_runs_and_ctrl_q_stops_it(monkeypatch, leaving):
    fake_pmag(monkeypatch, SLEEP)
    says = f"A command is still running. Fix: wait, or press Ctrl+C to stop it, then {leaving}."

    async def script(pilot, shown):
        await submit(pilot, shown, "/scan")
        await submit(pilot, shown, leaving)
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))
        running.append(shown.process)
        await pilot.press("ctrl+q")

    running = []
    drive(script, PORT)
    assert running[0].poll() is not None


def test_ctrl_c_stops_the_running_command_and_says_so(monkeypatch):
    fake_pmag(monkeypatch, SLEEP)

    async def script(pilot, shown):
        await submit(pilot, shown, "/scan")
        running.append(shown.process)
        await pilot.press("ctrl+c")
        await until(pilot, lambda: shown.process is None)
        assert "Stopped /scan." in output_text(shown)
        assert "It stopped with code" not in output_text(shown)
        assert shown.is_running

    running = []
    drive(script, PORT)
    assert running[0].poll() is not None


def test_ctrl_c_with_the_output_focused_stops_the_running_terminal_command():
    async def script(pilot, shown):
        await submit(pilot, shown, "!sleep 60")
        await until(pilot, lambda: shown.process is not None)
        running.append(shown.process)
        shown.query_one("#output").focus()
        await pilot.pause()
        assert shown.focused is shown.query_one("#output")
        await pilot.press("ctrl+c")
        await until(pilot, lambda: shown.process is None)
        assert "Stopped" in output_text(shown)

    running = []
    drive(script, PORT)
    assert running[0].poll() is not None


def test_ctrl_c_with_nothing_running_leaves_the_shell_as_it_was():
    async def script(pilot, shown):
        await pilot.press("ctrl+c")
        await pilot.pause(0.1)
        assert output_text(shown) == ""
        assert shown.is_running

    drive(script, PORT)


def test_a_signal_stops_the_app_and_what_it_started():
    stopped = []

    class Background:
        def stop(self):
            stopped.append("app")

    async def script(pilot, shown):
        shown.background = Background()
        os.kill(os.getpid(), signal.SIGTERM)
        await until(pilot, lambda: not shown.is_running)

    drive(script, PORT)
    assert stopped == ["app"]


class FakeBackground:
    started: ClassVar[list] = []
    alive = True
    opened = True

    def __init__(self, command, output=None, errors=None):
        self.started.append((command, output, errors))
        line = {"url": "http://127.0.0.1:4747", "opened": self.opened}
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(line) + "\n")

    def running(self):
        return self.alive

    def stop(self):
        pass


@pytest.fixture
def background(monkeypatch):
    FakeBackground.started = []
    FakeBackground.alive = True
    FakeBackground.opened = True
    monkeypatch.setattr(chat, "port_in_use", lambda port: False)
    monkeypatch.setattr(tools, "Detached", FakeBackground)
    return FakeBackground


def test_the_app_started_from_the_shell_writes_to_files_not_over_the_view(
    background,
):
    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: "Starting the app" in output_text(shown))

    drive(script, PORT)
    [(command, output, errors)] = background.started
    assert command[-2:] == ["--port", str(PORT)]
    assert output == Path.home() / ".pocketmagpie/app-start.json"
    assert errors == Path.home() / ".pocketmagpie/app.log"


def test_an_app_that_stops_at_once_says_where_to_look(background):
    FakeBackground.alive = False
    says = "The app stopped at once. Fix: see ~/.pocketmagpie/app.log."

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))

    drive(script, PORT)


def test_an_app_that_could_not_open_a_browser_says_where_to_watch(background):
    FakeBackground.opened = False
    says = chat.no_browser_note("http://127.0.0.1:4747")

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))

    drive(script, PORT)


def test_a_port_taken_by_another_program_says_so_in_the_shell(monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: False)
    says = f"Something is already using port {PORT}, so the app didn't start."

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))

    drive(script, PORT)


def test_the_app_probe_does_not_run_on_the_thread_of_the_view(monkeypatch):
    probed = []
    monkeypatch.setattr(
        chat, "port_in_use", lambda port: probed.append(threading.get_ident()) or False
    )
    monkeypatch.setattr(tools, "Detached", FakeBackground)
    FakeBackground.started = []

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: probed)

    drive(script, PORT)
    assert probed[0] != threading.get_ident()


def test_an_app_that_is_running_is_not_started_twice_but_opens_its_page_again(
    background, monkeypatch
):
    reopened = []
    monkeypatch.setattr(
        chat, "reopen_page", lambda port: reopened.append(threading.get_ident()) or True
    )

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: shown.background and not shown.launching)
        monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: "Opened the page again" in output_text(shown))

    drive(script, PORT)
    assert len(background.started) == 1
    assert reopened and reopened[0] != threading.get_ident()


def test_an_app_that_runs_but_does_not_answer_says_it_is_not_answering(background):
    says = f"The app at http://127.0.0.1:{PORT} isn't answering. Fix: /app restart"

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: shown.background and not shown.launching)
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))

    drive(script, PORT)
    assert len(background.started) == 1


def test_a_hung_app_on_the_port_says_to_restart(monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    monkeypatch.setattr(chat, "hung_app", lambda port: True)
    says = "isn't answering. Fix: /app restart"

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))

    drive(script, PORT)


def test_an_app_that_is_starting_says_so_and_a_restart_does_not_wait_for_it(
    background, monkeypatch
):
    waiting = threading.Event()
    monkeypatch.setattr(chat, "wait_for_app", lambda app: waiting.wait(10) and None)
    stopped = []
    monkeypatch.setattr(chat, "stop_app", lambda port: stopped.append(port) or False)
    says = f"The app is starting at http://127.0.0.1:{PORT}."

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: "Starting the app" in output_text(shown))
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in output_text(shown))
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: len(background.started) == 2)
        waiting.set()

    drive(script, PORT)
    assert stopped == [PORT]


def test_a_page_reopen_gives_up_the_launch_so_a_slow_page_does_not_hold_up_a_restart(
    monkeypatch, background
):
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    slow = threading.Event()
    monkeypatch.setattr(chat, "reopen_page", lambda port: slow.wait(10) or True)
    monkeypatch.setattr(chat, "stop_app", lambda port: True)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await pilot.pause(0.3)
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: "Stopped the app." in output_text(shown))
        slow.set()

    drive(script, PORT)


def test_another_app_on_the_port_is_asked_to_open_its_page_again(monkeypatch):
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    monkeypatch.setattr(chat, "reopen_page", lambda port: True)
    monkeypatch.setattr(tools, "Detached", lambda *a, **o: pytest.fail("started"))

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: "Opened the page again" in output_text(shown))

    drive(script, PORT)


def test_an_older_app_that_refuses_says_to_restart(monkeypatch):
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    monkeypatch.setattr(chat, "reopen_page", lambda port: None)
    says = "is running but didn't open its page. Fix: /app restart"

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))

    drive(script, PORT)


def test_restart_stops_the_apps_own_app_and_starts_a_new_one(background, monkeypatch):
    stopped = []
    monkeypatch.setattr(chat, "stop_app", lambda port: stopped.append(port) or False)
    first = []

    class Stoppable(FakeBackground):
        def stop(self):
            first.append(self)

    monkeypatch.setattr(tools, "Detached", Stoppable)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: shown.background and not shown.launching)
        old = shown.background
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: len(background.started) == 2 and shown.background)
        assert first == [old] and shown.background is not old

    drive(script, PORT)
    assert stopped == [PORT]


def test_restart_stops_another_app_on_the_port_and_starts(background, monkeypatch):
    monkeypatch.setattr(chat, "stop_app", lambda port: True)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: "Stopped the app." in output_text(shown))
        await until(pilot, lambda: len(background.started) == 1)

    drive(script, PORT)


def test_restart_refuses_another_program_on_the_port_and_starts_nothing(
    background, monkeypatch
):
    def refuse(port):
        raise UserError("Port 4747 is used by something else. Fix: quit it.")

    monkeypatch.setattr(chat, "stop_app", refuse)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: "used by something else" in output_text(shown))
        await until(pilot, lambda: not shown.launching)

    drive(script, PORT)
    assert background.started == []


def test_app_with_another_word_says_what_it_takes(trip):
    async def script(pilot, shown):
        await submit(pilot, shown, "/app now")
        await until(pilot, lambda: "Fix: /app restart" in output_text(shown))

    drive(script, PORT)


def test_leaving_while_the_app_probe_runs_stops_the_app_it_starts(monkeypatch):
    stops = []

    class Stoppable(FakeBackground):
        def stop(self):
            stops.append(self)

    Stoppable.started = []
    monkeypatch.setattr(chat, "port_in_use", lambda port: time.sleep(0.5) or False)
    monkeypatch.setattr(tools, "Detached", Stoppable)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await submit(pilot, shown, "/quit")

    drive(script, PORT)
    deadline = time.monotonic() + 5
    while len(stops) < len(Stoppable.started) or not Stoppable.started:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert len(stops) == len(Stoppable.started)


def test_a_second_app_command_while_it_starts_says_it_is_starting(monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: time.sleep(0.5) or False)
    monkeypatch.setattr(tools, "Detached", FakeBackground)
    FakeBackground.started = []
    says = f"The app is starting at http://127.0.0.1:{PORT}."

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: says in output_text(shown))

    drive(script, PORT)


def test_an_app_that_cannot_be_launched_says_why_and_can_be_tried_again(monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: False)
    attempts = []

    def refuse(*args, **options):
        attempts.append(1)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tools, "Detached", refuse)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: "Permission denied" in output_text(shown))
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: len(attempts) == 2)
        assert shown.is_running

    drive(script, PORT)


def test_an_app_that_failed_to_start_can_be_started_again(background):
    FakeBackground.alive = False

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await submit(pilot, shown, "/app")
        await until(pilot, lambda: len(background.started) == 2)

    drive(script, PORT)


def test_text_without_a_slash_gets_the_hint():
    async def script(pilot, shown):
        await submit(pilot, shown, "hello")
        await until(pilot, lambda: shell.USE_A_COMMAND in output_text(shown))

    drive(script, PORT)


def test_the_arrow_keys_bring_back_earlier_lines():
    async def script(pilot, shown):
        line = shown.query_one(Input)
        for text in ("one", "two"):
            await submit(pilot, shown, text)
        await pilot.press("up", "up")
        assert line.value == "one"
        await pilot.press("down", "down")
        assert line.value == ""

    drive(script, PORT)


def test_watching_has_no_input_and_shows_new_activity_lines(trip):
    async def script(pilot, shown):
        assert not shown.query_one(Input).display
        with recorded("request-tool 'like pmag scan'"):
            pass
        typed = "you: request-tool 'like pmag scan' (done)"
        await until(pilot, lambda: typed in output_text(shown))
        assert shell.WATCHING_NOTE in str(shown.query_one("#watching", Static).render())

    drive(script, PORT, "watch")


def test_watching_does_not_replay_the_history_of_a_folder_opened_later(
    trip, monkeypatch
):
    with recorded("old"):
        pass
    opened = []
    real = shell.active_folder

    def active_folder():
        if not opened:
            raise UserError("No folder is open.")
        return real()

    monkeypatch.setattr(shell, "active_folder", active_folder)

    async def script(pilot, shown):
        opened.append(True)
        await until(pilot, lambda: "Trip" in panel_text(shown))
        with recorded("new"):
            pass
        await until(pilot, lambda: "you: new (done)" in output_text(shown))
        assert "old" not in output_text(shown)

    drive(script, PORT, "watch")


def test_the_view_goes_back_to_manual_when_claudes_pane_is_gone(trip, monkeypatch):
    monkeypatch.setattr(shell, "_pane_finished", lambda pane: True)

    async def script(pilot, shown):
        await until(pilot, lambda: shown.mode == "manual")
        assert shown.query_one(Input).display
        assert "Claude has finished" in output_text(shown)

    drive(script, PORT, "beside", "%7")


def test_a_view_that_follows_no_pane_stays_read_only(trip, monkeypatch):
    monkeypatch.setattr(shell, "_pane_finished", lambda pane: pytest.fail("asked"))

    async def script(pilot, shown):
        await until(pilot, lambda: "Trip" in panel_text(shown))
        assert shown.mode == "watch"

    drive(script, PORT, "watch")


@pytest.mark.parametrize(
    ("listed", "finished"),
    [
        ("%1 0\n%7 0", False),
        ("%1 0\n%7 1", True),
        ("%1 0", True),
        (UserError("tmux did not answer"), False),
    ],
)
def test_a_pane_is_finished_when_it_is_gone_or_dead(monkeypatch, listed, finished):
    def run_tmux(*args):
        if isinstance(listed, Exception):
            raise listed
        return listed

    monkeypatch.setattr(shell.tools, "run_tmux", run_tmux)
    assert shell._pane_finished("%7") is finished


@pytest.fixture
def claude_installed(monkeypatch):
    monkeypatch.setattr(
        shell.shutil, "which", lambda name: "/bin/claude" if name == "claude" else None
    )


def test_ai_in_the_shell_leaves_the_view_to_start_claude(trip, claude_installed):
    async def script(pilot, shown):
        await submit(pilot, shown, "/ai")

    assert drive(script, PORT).return_value == "ai"


@pytest.fixture
def chat_lock():
    held = []

    def hold(pane):
        path = Path.home() / ".pocketmagpie/chat.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT)
        held.append(fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.write(fd, json.dumps({"pid": os.getpid(), "pane": pane}).encode())

    yield hold
    for fd in held:
        os.close(fd)


def test_ai_in_the_shell_with_no_folder_open_says_to_open_one_and_stays(
    claude_installed,
):
    fix = "No folder is open. Fix: /open <path>"

    async def script(pilot, shown):
        await submit(pilot, shown, "/ai")
        await until(pilot, lambda: fix in " ".join(output_text(shown).split()))
        assert shown.is_running

    assert drive(script, PORT).return_value is None


def test_ai_in_the_shell_with_an_unreadable_folder_says_so_and_stays(
    claude_installed, monkeypatch
):
    def denied():
        raise PermissionError(1, "Operation not permitted", "/x")

    monkeypatch.setattr(
        shell, "config", lambda: type("C", (), {"active_folder": Path("/x")})()
    )
    monkeypatch.setattr(shell, "active_folder", denied)

    async def script(pilot, shown):
        await submit(pilot, shown, "/ai")
        await until(pilot, lambda: "You can't read" in output_text(shown))
        assert shown.is_running

    assert drive(script, PORT).return_value is None


def test_ai_in_the_shell_without_claude_code_says_how_to_get_it_and_stays(
    trip, monkeypatch
):
    monkeypatch.setattr(shell.shutil, "which", lambda name: None)

    async def script(pilot, shown):
        await submit(pilot, shown, "/ai")
        await until(pilot, lambda: chat.CLAUDE_MISSING in output_text(shown))
        assert shown.is_running

    assert drive(script, PORT).return_value is None


def test_ai_in_the_shell_with_a_chat_in_another_terminal_says_so_and_stays(
    trip, chat_lock
):
    chat_lock(None)

    async def script(pilot, shown):
        await submit(pilot, shown, "/ai")
        await until(pilot, lambda: "Claude is already running" in output_text(shown))
        assert shown.is_running

    assert drive(script, PORT).return_value is None


@pytest.fixture
def claude(monkeypatch, trip, claude_installed):
    seen = {"kit": 0, "started": [], "waits": []}

    def install_kit():
        seen["kit"] += 1
        return chat.Installed(True, [])

    monkeypatch.setattr(chat, "install_kit", install_kit)

    def start(port, wait):
        seen["started"].append(port)
        seen["waits"].append(wait)
        return 4

    monkeypatch.setattr(chat, "start", start)
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    return seen


def test_inside_tmux_claude_is_split_off_to_the_left_and_the_view_follows(
    claude, monkeypatch
):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    monkeypatch.setenv("TMUX", "x")
    monkeypatch.setenv("TMUX_PANE", "%2")
    opened = []
    monkeypatch.setattr(
        shell.tools, "run_tmux", lambda *args: opened.append(args) or "%9"
    )
    monkeypatch.setattr(
        shell, "open_shell", lambda *args, **options: opened.append(args) or 0
    )
    assert shell.start_ai(PORT) == 0
    [split, view] = opened
    assert split[0] == "split-window"
    assert "-b" in split
    assert "-d" not in split
    assert split[-3:] == ("--pane", "--port", str(PORT))
    assert view == (PORT, "beside", "%9")
    assert claude["kit"] == 1


def test_inside_tmux_with_no_pane_claude_starts_here_not_in_a_broken_split(
    claude, monkeypatch
):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    monkeypatch.setenv("TMUX", "x")
    assert shell.start_ai(PORT) == 4
    assert claude["started"] == [PORT]


def test_without_tmux_claude_starts_here_after_saying_how_to_watch(claude, capsys):
    assert shell.start_ai(PORT) == 4
    assert "pmag shell --watch" in capsys.readouterr().out
    assert claude["kit"] == 1


def test_the_pane_that_runs_claude_does_not_split(claude, monkeypatch, capsys):
    monkeypatch.setattr(
        shell.shutil,
        "which",
        lambda name: "/bin/claude" if name == "claude" else pytest.fail("looked"),
    )
    assert shell.start_ai(PORT, here=True) == 4
    assert "pmag shell --watch" not in capsys.readouterr().out


@pytest.mark.parametrize(
    ("args", "tmux", "mode", "tmux_args", "claude"),
    [
        (["--ai"], None, "ai", None, chat.COMMAND),
        (["--ai"], "/bin/tmux", "ai", ["tmux", "new-session"], None),
        (["--watch"], None, "watch", None, None),
    ],
)
def test_the_json_says_what_would_start_and_starts_nothing(
    monkeypatch, args, tmux, mode, tmux_args, claude
):
    monkeypatch.setattr(shell.shutil, "which", lambda name: tmux)
    monkeypatch.delenv("TMUX", raising=False)
    result = CliRunner().invoke(app, ["shell", *args, "--json"])
    found = json.loads(result.stdout)
    assert found["mode"] == mode
    assert (
        found["tmux"] is None if tmux_args is None else found["tmux"][:2] == tmux_args
    )
    assert found["claude"] == claude


def test_a_closed_stdin_is_not_a_terminal(monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)
    assert chat.at_a_terminal() is False


def test_claude_can_not_open_the_shell(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr(chat, "at_a_terminal", lambda: True)
    monkeypatch.setattr(shell, "open_shell", lambda port: pytest.fail("opened"))
    for args in ([], ["shell"], ["shell", "--json"], ["shell", "--ai"]):
        result = CliRunner().invoke(app, args)
        assert result.exit_code != 0
        assert "Fix:" in result.stderr


@pytest.mark.parametrize("args", [[], ["shell"], ["shell", "--watch"]])
def test_opening_the_shell_writes_nothing_to_the_activity_log(trip, monkeypatch, args):
    with recorded("scan"):
        pass
    log = trip.state / "activity.jsonl"
    before = log.read_bytes()
    monkeypatch.setattr(chat, "at_a_terminal", lambda: True)
    monkeypatch.setattr(shell, "open_shell", lambda *a: 0)
    assert CliRunner().invoke(app, args).exit_code == 0
    assert log.read_bytes() == before


def test_a_brief_with_only_people_or_a_song_counts_as_set(trip):
    set_brief(trip, {"song": "Music/a.mp3"})
    assert "Brief: set. See it with /brief" in shell.panel_lines(PORT, COMMANDS).lines


def test_a_folder_opened_by_someone_else_does_not_print_its_old_history(trip, tmp_path):
    with recorded("scan"):
        pass
    seen, _ = shell._new_activity(None)
    other = tmp_path / "Other"
    other.mkdir()
    open_folder(other)
    with recorded("old"):
        pass
    now, fresh = shell._new_activity(seen)
    assert fresh == []
    assert now.root != seen.root
    with recorded("new"):
        pass
    assert [each.command for each in shell._new_activity(now)[1]] == ["new"]


def test_stopping_a_command_also_stops_what_it_started():
    process = tools.start_streaming(HOLDS_A_GRANDCHILD, dict(os.environ))
    with process:
        assert process.stdout
        grandchild = process.stdout.readline().decode().strip()
        tools.stop_process(process)
    assert eventually(lambda: _state(grandchild) in ("", "Z"))


def _state(pid: str) -> str:
    found = subprocess.run(
        ["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True, check=False
    )
    return found.stdout.strip()


def eventually(condition) -> bool:
    for _ in range(40):
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_pmag_with_no_arguments_prints_exactly_the_help_when_not_at_a_terminal():
    bare = CliRunner().invoke(app, [])
    helped = CliRunner().invoke(app, ["--help"])
    assert (bare.exit_code, helped.exit_code) == (2, 0)
    assert "Usage:" in helped.stdout
    assert bare.stdout == helped.stdout


def test_two_dashes_alone_do_not_open_the_shell(monkeypatch):
    monkeypatch.setattr(chat, "at_a_terminal", lambda: True)
    monkeypatch.setattr(shell, "open_shell", lambda port: pytest.fail("opened"))
    result = CliRunner().invoke(app, ["--"])
    assert "Fix: pmag --help" in result.stderr


def test_a_chat_that_is_running_in_a_pane_is_attached_to_from_outside_tmux(
    claude, chat_lock, monkeypatch
):
    chat_lock("%3")
    attached = []
    monkeypatch.setattr(
        shell.tools,
        "run_attached",
        lambda command, cwd, env: attached.append(command) or 5,
    )
    assert shell.start_ai(PORT) == 5
    assert attached == [["tmux", "attach-session", "-t", "%3"]]
    assert claude["kit"] == 0 and claude["started"] == []


def test_a_chat_that_is_running_in_a_pane_is_switched_to_from_inside_tmux(
    claude, chat_lock, monkeypatch
):
    chat_lock("%3")
    monkeypatch.setenv("TMUX", "x")
    asked = []
    monkeypatch.setattr(shell.tools, "run_tmux", lambda *args: asked.append(args) or "")
    assert shell.start_ai(PORT) == 0
    assert asked[-2:] == [("switch-client", "-t", "%3"), ("select-pane", "-t", "%3")]
    assert claude["started"] == []


def test_a_running_chat_is_joined_with_no_folder_open(chat_lock, monkeypatch):
    chat_lock("%3")
    monkeypatch.delenv("TMUX", raising=False)
    attached = []
    monkeypatch.setattr(
        shell.tools, "run_attached", lambda command, cwd, env: attached.append(command)
    )
    shell.start_ai(PORT)
    assert attached == [["tmux", "attach-session", "-t", "%3"]]


def test_detaching_from_the_chat_says_how_to_go_back(
    claude, chat_lock, monkeypatch, capsys
):
    chat_lock("%3")
    monkeypatch.setattr(shell.tools, "run_attached", lambda command, cwd, env: 0)
    shell.start_ai(PORT)
    assert (
        "Claude is still running in tmux. Fix: run pmag chat to go back to it."
        in capsys.readouterr().out
    )


class FakeShell:
    _exception = None

    def __init__(self, answers):
        self.made = []
        self.answers = iter(answers)

    def __call__(self, *args, **options):
        self.made.append(options.get("note"))
        return self

    def run(self):
        return next(self.answers)


def test_detaching_from_the_chat_started_in_the_shell_says_so_in_the_shell(
    claude, chat_lock, monkeypatch
):
    chat_lock("%3")
    monkeypatch.setattr(shell.tools, "run_attached", lambda command, cwd, env: 0)
    shown = FakeShell(["ai", None])
    monkeypatch.setattr(shell, "ShellApp", shown)
    shell.open_shell(PORT)
    assert shown.made == [None, shell.STILL_IN_TMUX]


def test_the_chat_started_from_the_shell_retries_with_ai_and_waits_to_go_back(
    claude, monkeypatch
):
    monkeypatch.setattr(shell, "ShellApp", FakeShell(["ai", None]))
    shell.open_shell(PORT)
    assert claude["waits"] == [shell.BACK_TO_THE_SHELL]


def test_the_chat_started_by_pmag_chat_retries_with_pmag_chat_and_does_not_wait(claude):
    shell.start_ai(PORT)
    assert claude["waits"] == [None]


def test_the_chat_in_the_split_pane_retries_with_ai_and_waits_to_close(claude):
    shell.start_ai(PORT, here=True, pane=True)
    assert claude["waits"] == ["Press Enter to close."]


@pytest.fixture
def split_refused(claude, monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setenv("TMUX", "x")
    monkeypatch.setenv("TMUX_PANE", "%2")

    def refused(*args):
        raise UserError("tmux failed: invalid -l value")

    monkeypatch.setattr(shell.tools, "run_tmux", refused)


SPLIT_REFUSED = (
    "tmux couldn't split this window (invalid -l value). Fix: make the window wider, "
    "or update tmux to 3.1 or newer; Claude runs in this terminal for now."
)


def test_a_split_that_tmux_refuses_runs_claude_in_this_terminal(
    split_refused, claude, capsys
):
    assert shell.start_ai(PORT) == 4
    assert claude["started"] == [PORT]
    assert SPLIT_REFUSED in capsys.readouterr().out
    assert claude["waits"] == [None]


def test_a_split_that_tmux_refuses_from_the_shell_runs_claude_in_this_terminal(
    split_refused, claude, monkeypatch, capsys
):
    monkeypatch.setattr(shell, "ShellApp", FakeShell(["ai", None]))
    shell.open_shell(PORT)
    assert claude["started"] == [PORT]
    assert SPLIT_REFUSED in capsys.readouterr().out


@pytest.mark.parametrize("inside_tmux", [True, False])
def test_chat_from_a_deleted_folder_starts_from_home(
    claude, in_a_deleted_folder, monkeypatch, inside_tmux
):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/" + name)
    if inside_tmux:
        monkeypatch.setenv("TMUX", "x")
        monkeypatch.setenv("TMUX_PANE", "%2")
    places = []
    monkeypatch.setattr(
        shell.tools,
        "run_tmux",
        lambda *args: places.append(args[args.index("-c") + 1]) or "%9",
    )
    monkeypatch.setattr(
        shell.tools,
        "run_attached",
        lambda command, cwd, env: places.append(str(cwd)) or 0,
    )
    monkeypatch.setattr(shell, "open_shell", lambda *args, **options: 0)
    shell.start_ai(PORT)
    assert places == [str(Path.home())]


def test_a_chat_that_cannot_be_joined_sends_the_shell_back_up_saying_why(
    trip, claude, chat_lock, monkeypatch
):
    chat_lock(None)
    shown = FakeShell(["ai", None])
    monkeypatch.setattr(shell, "ShellApp", shown)
    assert shell.open_shell(PORT) == 0
    assert shown.made == [None, chat.ALREADY_RUNNING]
    assert claude["started"] == []


def test_a_chat_whose_pane_cannot_be_reached_sends_the_shell_back_up_saying_why(
    trip, claude, chat_lock, monkeypatch
):
    chat_lock("%3")
    refusal = "tmux can't find the pane. Fix: quit the chat."

    def broken(*args):
        raise UserError(refusal)

    monkeypatch.setattr(shell.tools, "run_tmux", broken)
    monkeypatch.setenv("TMUX", "x")
    shown = FakeShell(["ai", None])
    monkeypatch.setattr(shell, "ShellApp", shown)
    assert shell.open_shell(PORT) == 0
    assert shown.made == [None, refusal]
    assert claude["started"] == []


def test_an_activity_line_shows_when_it_ended_and_says_done(trip):
    at = datetime(2026, 1, 1, 10, 0, 0).astimezone()
    line = Activity(
        at=at, seconds=90, actor="claude", command="chat", changed={}, result="ok"
    )
    assert (
        shell._activity_line(line)
        == f"{at + timedelta(seconds=90):%H:%M:%S} Claude: chat (done)"
    )
    assert shell._activity_line(line.model_copy(update={"result": "stopped"})).endswith(
        "(stopped)"
    )


def test_inside_tmux_claude_gets_the_wider_share_of_the_split(monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    monkeypatch.setenv("TMUX", "x")
    monkeypatch.setenv("TMUX_PANE", "%2")
    split = shell._plan_ai(PORT, False).tmux
    assert split[split.index("-l") + 1] == "65%"


def test_the_session_plan_turns_on_mouse_for_its_own_session_only(monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    monkeypatch.delenv("TMUX", raising=False)
    plan = shell._plan_ai(PORT, False)
    name = plan.tmux[plan.tmux.index("-s") + 1]
    assert plan.tmux[-6:] == [";", "set-option", "-t", name, "mouse", "on"]


def test_the_output_keeps_eight_rows_beside_claude_in_an_80_by_24_window(trip):
    claude_share = int(shell.CLAUDE_PANE_SHARE.rstrip("%")) / 100
    beside_claude = 80 - round(80 * claude_share) - 1

    async def script(pilot, shown):
        await pilot.pause(0.2)
        assert shown.query_one("#output").region.height >= 8

    drive(script, PORT, "beside", "%7", size=(beside_claude, 24))


def test_the_note_beside_claude_mentions_clicking_only_when_pmag_made_the_session(
    trip, monkeypatch
):
    assert "lick" not in shell.BESIDE_NOTE

    async def script(pilot, shown):
        assert (
            str(shown.query_one("#watching").render()) == shell.BESIDE_NOTE_WITH_CLICK
        )

    drive(script, PORT, "beside", "%7", None, True)
    monkeypatch.setattr(
        shell.tools, "run_tmux", lambda *args: f"{shell.SESSION_PREFIX}-9"
    )
    assert shell._in_own_session()
    monkeypatch.setattr(shell.tools, "run_tmux", lambda *args: "work")
    assert not shell._in_own_session()


def test_a_split_inside_the_users_tmux_leaves_mouse_alone(monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    monkeypatch.setenv("TMUX", "x")
    monkeypatch.setenv("TMUX_PANE", "%2")
    assert "mouse" not in shell._plan_ai(PORT, False).tmux


def test_the_beside_pane_does_not_advertise_ai(trip):
    async def script(pilot, shown):
        assert "/ai" not in shown.query_one(Input).placeholder
        assert "Ctrl+B" in shell.BESIDE_NOTE

    drive(script, PORT, "beside", "%7")


def test_the_beside_placeholder_comes_back_without_ai_after_a_command(
    trip, monkeypatch
):
    fake_pmag(monkeypatch)

    async def script(pilot, shown):
        await submit(pilot, shown, "/status")
        await until(pilot, lambda: "['status']" in output_text(shown))
        await until(pilot, lambda: "Running" not in shown.query_one(Input).placeholder)
        assert "/ai" not in shown.query_one(Input).placeholder

    drive(script, PORT, "beside", "%7")


def steps_styles(statuses):
    found = pipeline.Status.model_construct(
        steps={name: StepStatus(status=status) for name, status in statuses.items()},
        project={},
    )
    line = shell._steps_line(found)
    return {line.plain[span.start : span.end]: span.style for span in line.spans}


def test_a_failed_step_is_styled_red():
    assert steps_styles({"song": "failed"}) == {"failed": "red"}


def test_a_ready_step_is_styled_green():
    assert steps_styles({"scan": "ready"}) == {"ready": "green"}


@pytest.mark.parametrize("mode", ["watch", "beside", "manual"])
def test_a_long_panel_at_a_small_screen_leaves_the_output_and_note_on_screen(
    trip, monkeypatch, mode
):
    long_lines = [f"A long line {number} " + "word " * 30 for number in range(30)]
    monkeypatch.setattr(shell, "_status_lines", lambda folder, port: long_lines)
    monkeypatch.setattr(shell, "_app_line", lambda port: "App: not running")
    for _ in range(8):
        with recorded("status"):
            pass

    async def script(pilot, shown):
        await until(pilot, lambda: "A long line 0" in panel_text(shown))
        await pilot.pause(0.2)
        screen = shown.screen.region
        shown_names = {
            "watch": ["#watching"],
            "beside": ["#line", "#watching"],
            "manual": ["#line"],
        }
        for name in [*shown_names[mode], "#output"]:
            assert shown.query_one(name).region.height > 0
            assert screen.contains_region(shown.query_one(name).region)

    drive(script, PORT, mode, size=(80, 24))


def test_manual_mode_keeps_only_the_newest_activity_that_fits_with_the_app_line(
    trip, monkeypatch
):
    monkeypatch.setattr(
        shell, "_status_lines", lambda folder, port: ["Trip", "App: not running"]
    )
    for number in range(8):
        with recorded(f"step{number}"):
            pass

    async def script(pilot, shown):
        await until(pilot, lambda: "step7" in panel_text(shown))
        text = panel_text(shown)
        assert "App: not running" in text
        assert "step6" in text
        assert "step5" not in text

    drive(script, PORT, size=(80, 12))


def test_a_smaller_window_trims_the_panel_at_once(trip, monkeypatch):
    monkeypatch.setattr(
        shell, "_status_lines", lambda folder, port: ["Trip", "App: not running"]
    )
    for number in range(8):
        with recorded(f"step{number}"):
            pass

    async def script(pilot, shown):
        await until(pilot, lambda: "step3" in panel_text(shown))
        await pilot.resize_terminal(80, 12)
        await pilot.pause()
        text = panel_text(shown)
        assert "step6" in text
        assert "step5" not in text

    drive(script, PORT, size=(80, 24))


def test_watching_leaves_activity_out_of_the_panel_and_manual_keeps_it(trip):
    with recorded("scan"):
        pass

    async def script(pilot, shown):
        await until(pilot, lambda: "Trip" in panel_text(shown))
        await pilot.pause(0.2)
        panels.append(panel_text(shown))

    panels = []
    drive(script, PORT, "watch")
    drive(script, PORT)
    assert "you: scan" not in panels[0]
    assert "you: scan" in panels[1]


def test_a_key_in_watch_mode_says_it_is_read_only_once(trip):
    async def script(pilot, shown):
        await pilot.press("a", "enter", "b")
        await until(pilot, lambda: shell.READ_ONLY_NOTE in output_text(shown))
        assert output_text(shown).count(shell.READ_ONLY_NOTE) == 1

    drive(script, PORT, "watch")


def test_a_followed_pane_takes_a_slash_command_as_you_terminal(trip, monkeypatch):
    fake_pmag(monkeypatch)
    monkeypatch.setenv("PMAG_ACTOR", "claude")

    async def script(pilot, shown):
        assert shown.query_one(Input).display
        await submit(pilot, shown, "/status")
        await until(pilot, lambda: "['status'] you-terminal ''" in output_text(shown))

    drive(script, PORT, "beside", "%7")


def test_a_followed_pane_echoes_only_claudes_activity(trip, monkeypatch):
    async def script(pilot, shown):
        monkeypatch.setenv("PMAG_ACTOR", "claude")
        with recorded("request-tool 'like pmag scan'"):
            pass
        monkeypatch.setenv("PMAG_ACTOR", "you-terminal")
        with recorded("status"):
            pass
        claude = "Claude: request-tool 'like pmag scan' (done)"
        await until(pilot, lambda: claude in output_text(shown))
        await pilot.pause(1.5)
        assert "you: status" not in output_text(shown)
        assert "request-tool" not in panel_text(shown)

    drive(script, PORT, "beside", "%7")


@pytest.mark.parametrize(
    ("typed", "says"),
    [
        ("/ai", shell.CLAUDE_IS_ON_THE_LEFT),
        ("/chat", shell.CLAUDE_IS_ON_THE_LEFT),
        ("/quit", shell.CLAUDE_IS_STILL_WORKING),
    ],
)
def test_a_followed_pane_refuses_ai_chat_and_quit(trip, monkeypatch, typed, says):
    monkeypatch.setattr(shell, "chat_to_join", lambda: pytest.fail("looked for a chat"))

    async def script(pilot, shown):
        await submit(pilot, shown, typed)
        await until(pilot, lambda: says in " ".join(output_text(shown).split()))
        assert shown.is_running

    app = drive(script, PORT, "beside", "%7")
    assert app.return_value is None


def test_typing_in_a_followed_pane_goes_to_its_own_line_not_to_claude(trip):
    async def script(pilot, shown):
        await pilot.press("h", "i")
        assert shown.query_one(Input).value == "hi"
        assert shell.READ_ONLY_NOTE not in output_text(shown)

    drive(script, PORT, "beside", "%7")


def test_ctrl_q_still_closes_a_followed_pane(trip):
    async def script(pilot, shown):
        await pilot.press("ctrl+q")

    shown = drive(script, PORT, "beside", "%7")
    assert not shown.is_running


def test_the_view_with_no_pane_to_follow_shows_the_read_only_note(trip):
    async def script(pilot, shown):
        await pilot.press("a")
        await until(pilot, lambda: shell.READ_ONLY_NOTE in output_text(shown))

    drive(script, PORT, "watch")


def test_the_input_says_a_command_is_running_until_it_ends(monkeypatch):
    fake_pmag(monkeypatch, SLEEP)

    async def script(pilot, shown):
        await submit(pilot, shown, "/scan")
        line = shown.query_one(Input)
        assert line.placeholder == "Running /scan… Ctrl+C stops it"
        tools.stop_process(shown.process)
        await until(pilot, lambda: shown.process is None)
        assert "Running" not in line.placeholder

    drive(script, PORT)


def test_help_for_a_command_says_it_runs_help_for_it(monkeypatch):
    fake_pmag(monkeypatch, SLEEP)

    async def script(pilot, shown):
        await submit(pilot, shown, "/help scan")
        assert shown.query_one(Input).placeholder.startswith("Running /help scan…")
        tools.stop_process(shown.process)
        await until(pilot, lambda: shown.process is None)

    drive(script, PORT)


def test_a_bang_line_is_a_terminal_route():
    assert shell.route("!ls -l", {}) == shell.Route(terminal="ls -l")


def test_tab_in_a_folder_that_can_be_listed_but_not_entered_does_not_crash(
    tmp_path, monkeypatch
):
    (tmp_path / "a1").touch()
    (tmp_path / "a2").touch()

    def refused(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "is_dir", refused)
    assert shell.complete_path("a", tmp_path).choices == ["a1", "a2"]


def test_a_command_that_reads_the_terminal_fails_instead_of_hanging():
    process = tools.start_streaming(["sh", "-c", "cat /dev/tty"], dict(os.environ))
    assert tools.stream_lines(process, lambda lines: None) != 0


def test_output_lines_split_on_any_newline_and_keep_an_unfinished_last_line():
    process = tools.start_streaming(
        ["printf", "one\\r\\ntwo\\rthree\\nfour"], dict(os.environ)
    )
    lines: list[str] = []
    tools.stream_lines(process, lines.extend)
    assert lines == ["one", "two", "three", "four"]


def test_a_job_in_its_own_session_does_not_keep_the_output_open():
    leaves_its_group = (
        f"{sys.executable} -c 'import os, time; os.setsid(); time.sleep(10)'"
    )
    process = tools.start_streaming(
        ["sh", "-c", f"{leaves_its_group} & echo started"], dict(os.environ)
    )
    started = time.monotonic()
    lines: list[str] = []
    tools.stream_lines(process, lines.extend)
    assert lines == ["started"]
    assert time.monotonic() - started < 5


def press_tab(shown, line):
    shown.query_one(Input).value = line
    shown.query_one(Input).cursor_position = len(line)
    shown.action_complete()


def test_one_folder_match_is_completed_with_a_slash(tmp_path):
    (tmp_path / "Movies").mkdir()
    assert shell.complete_path("Mo", tmp_path) == shell.PathCompletion("Movies/", [])


def test_one_file_match_is_completed_with_a_space(tmp_path):
    (tmp_path / "notes.txt").touch()
    assert shell.complete_path("no", tmp_path) == shell.PathCompletion("notes.txt ", [])


def test_several_matches_give_the_shared_start_and_the_choices(tmp_path):
    (tmp_path / "Movies").mkdir()
    (tmp_path / "Music").touch()
    found = shell.complete_path("M", tmp_path)
    assert found == shell.PathCompletion("M", ["Movies/", "Music"])


def test_more_matches_than_fit_say_how_many_more(tmp_path):
    for number in range(shell.MAX_SUGGESTIONS + 3):
        (tmp_path / f"clip{number:02}").touch()
    assert shell.complete_path("cl", tmp_path).choices[-1] == "…and 3 more"


def test_a_tilde_alone_completes_to_home():
    assert shell.complete_path("~", Path("/")).text == "~/"


def test_a_name_here_that_starts_with_a_tilde_is_not_read_as_a_home(tmp_path):
    (tmp_path / "~notes").touch()
    assert shell.complete_path("~no", tmp_path).text == "./~notes "


def test_a_tilde_for_an_unknown_user_leaves_the_word_unchanged():
    word = "~nosuchuser9/"
    assert shell.complete_path(word, Path("/")) == shell.PathCompletion(word, [])


def test_a_tilde_is_kept_in_what_is_written_back(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "Movies").mkdir()
    assert shell.complete_path("~/Mo", Path("/")).text == "~/Movies/"


def test_hidden_names_complete_only_after_a_dot(tmp_path):
    (tmp_path / ".config").mkdir()
    assert shell.complete_path("", tmp_path) == shell.PathCompletion("", [])
    assert shell.complete_path(".c", tmp_path).text == ".config/"


def test_a_name_with_a_space_comes_back_escaped(tmp_path):
    (tmp_path / "My Trip").mkdir()
    assert shell.complete_path("My", tmp_path).text == "My\\ Trip/"


def test_an_escaped_space_in_the_typed_word_is_read_as_a_space(tmp_path):
    (tmp_path / "My Trip").mkdir()
    assert shell.complete_path("My\\ T", tmp_path).text == "My\\ Trip/"


@pytest.mark.parametrize("quote", ['"', "'"])
def test_a_folder_after_an_opening_quote_completes_inside_it(tmp_path, quote):
    (tmp_path / "My Trip").mkdir()
    found = shell.complete_path(f"{quote}My", tmp_path)
    assert found.text == f"{quote}My Trip/"


def test_a_file_after_an_opening_quote_closes_the_quote(tmp_path):
    (tmp_path / "my notes.txt").touch()
    assert shell.complete_path('"my', tmp_path).text == '"my notes.txt" '


def test_tab_inside_a_quote_completes_the_whole_quoted_name(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "my notes.txt").touch()

    async def script(pilot, shown):
        press_tab(shown, '!ls "my no')
        assert shown.query_one(Input).value == '!ls "my notes.txt" '
        await pilot.pause()

    drive(script, PORT)


def test_nothing_found_leaves_the_word_unchanged(tmp_path):
    assert shell.complete_path("zzz", tmp_path) == shell.PathCompletion("zzz", [])


def test_a_missing_folder_leaves_the_word_unchanged(tmp_path):
    assert shell.complete_path("nope/a", tmp_path) == shell.PathCompletion("nope/a", [])


def test_tab_completes_the_last_word_as_a_path(tmp_path):
    (tmp_path / "Movies").mkdir()

    async def script(pilot, shown):
        press_tab(shown, f"/open {tmp_path}/Mo")
        assert shown.query_one(Input).value == f"/open {tmp_path}/Movies/"
        await pilot.pause()

    drive(script, PORT)


def test_tab_completes_the_word_before_the_cursor_and_keeps_the_rest(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Movies").mkdir()

    async def script(pilot, shown):
        line = shown.query_one(Input)
        line.value = "!ls Mo -l"
        line.cursor_position = len("!ls Mo")
        shown.action_complete()
        assert line.value == "!ls Movies/ -l"
        assert line.cursor_position == len("!ls Movies/")
        await pilot.pause()

    drive(script, PORT)


@pytest.fixture
def in_a_deleted_folder(tmp_path, monkeypatch):
    gone = tmp_path / "gone"
    gone.mkdir()
    monkeypatch.chdir(gone)
    gone.rmdir()


def test_tab_in_a_deleted_folder_says_how_to_leave(in_a_deleted_folder):
    async def script(pilot, shown):
        press_tab(shown, "!ls x")
        await until(pilot, lambda: "This folder was deleted" in output_text(shown))

    drive(script, PORT)


def test_ai_in_a_deleted_folder_says_how_to_leave(in_a_deleted_folder):
    async def script(pilot, shown):
        await submit(pilot, shown, "/ai")
        await until(pilot, lambda: "This folder was deleted" in output_text(shown))

    drive(script, PORT)


def test_terminal_mode_in_a_deleted_folder_says_how_to_leave(in_a_deleted_folder):
    async def script(pilot, shown):
        line = shown.query_one(Input)
        line.value = "!"
        await until(pilot, lambda: shell.GO_HOME in str(line.border_title))

    drive(script, PORT)


def test_tab_on_the_first_word_of_a_bang_line_completes_after_the_bang(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Movies").mkdir()

    async def script(pilot, shown):
        press_tab(shown, "!Mo")
        assert shown.query_one(Input).value == "!Movies/"
        await pilot.pause()

    drive(script, PORT)


def test_a_terminal_command_streams_python_output_unbuffered(monkeypatch):
    monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)

    async def script(pilot, shown):
        await submit(pilot, shown, "!echo unbuffered=$PYTHONUNBUFFERED")
        await until(pilot, lambda: "unbuffered=1" in output_text(shown))

    drive(script, PORT)


def test_a_flood_of_output_ends_with_its_latest_lines_shown(monkeypatch):
    monkeypatch.setattr(shell, "MAX_OUTPUT_LINES", 50)

    async def script(pilot, shown):
        await submit(pilot, shown, "!seq 1 300000")
        await until(pilot, lambda: shown.process is None)
        assert output_text(shown).endswith("300000")

    drive(script, PORT)


def test_output_waiting_to_be_shown_keeps_the_latest_lines_and_counts_the_rest():
    waiting = shell.WaitingOutput(keep=2)
    waiting.add(["a", "b"])
    waiting.add(["c"])
    assert waiting.take() == (1, ["b", "c"])


def test_a_job_left_in_the_background_does_not_keep_the_command_running():
    async def script(pilot, shown):
        await submit(pilot, shown, "!sleep 40 & echo started")
        await until(pilot, lambda: "started" in output_text(shown))
        await until(pilot, lambda: shown.process is None)

    drive(script, PORT)


def test_a_missing_shell_program_falls_back_to_sh(monkeypatch):
    monkeypatch.setenv("SHELL", "/nonexistent/zsh")

    async def script(pilot, shown):
        await submit(pilot, shown, "!echo fell back")
        await until(pilot, lambda: "fell back" in output_text(shown))

    drive(script, PORT)


def test_the_output_area_keeps_only_the_latest_lines(monkeypatch):
    monkeypatch.setattr(shell, "MAX_OUTPUT_LINES", 50)

    async def script(pilot, shown):
        await submit(pilot, shown, "!seq 1 200")
        await until(pilot, lambda: not shown.process and "200" in output_text(shown))
        assert len(shown.query_one("#output", RichLog).lines) <= 50

    drive(script, PORT)


def test_cd_changes_the_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "inside").mkdir()

    async def script(pilot, shown):
        await submit(pilot, shown, "!cd inside")
        await until(pilot, lambda: "Now in" in output_text(shown))
        assert Path.cwd() == tmp_path / "inside"

    drive(script, PORT)


def test_cd_to_a_missing_folder_stays_and_says_what_to_do(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    async def script(pilot, shown):
        await submit(pilot, shown, "!cd /nope")
        await until(pilot, lambda: "There is no folder /nope." in output_text(shown))
        assert "Fix: !ls" in output_text(shown)
        assert Path.cwd() == tmp_path

    drive(script, PORT)


def test_cd_to_an_unknown_users_home_says_what_to_do():
    async def script(pilot, shown):
        await submit(pilot, shown, "!cd ~nosuchuser9")
        await until(
            pilot, lambda: "There is no user ~nosuchuser9" in output_text(shown)
        )

    drive(script, PORT)


def test_cd_expands_variables(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "inside").mkdir()
    monkeypatch.setenv("PLACE", str(tmp_path / "inside"))

    async def script(pilot, shown):
        await submit(pilot, shown, "!cd $PLACE")
        await until(pilot, lambda: "Now in" in output_text(shown))
        assert Path.cwd() == tmp_path / "inside"

    drive(script, PORT)


def test_cd_dash_goes_back_to_the_previous_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "inside").mkdir()

    async def script(pilot, shown):
        await submit(pilot, shown, "!cd inside")
        await submit(pilot, shown, "!cd -")
        await until(pilot, lambda: Path.cwd() == tmp_path)

    drive(script, PORT)


def test_cd_dash_with_no_previous_folder_says_what_to_do():
    async def script(pilot, shown):
        await submit(pilot, shown, "!cd -")
        await until(pilot, lambda: shell.NO_PREVIOUS_FOLDER in output_text(shown))

    drive(script, PORT)


def test_a_redirected_background_job_is_stopped_when_its_command_ends():
    process = tools.start_streaming(
        ["sh", "-c", "sleep 30 >/dev/null 2>&1 & echo $!"], dict(os.environ)
    )
    lines: list[str] = []
    tools.stream_lines(process, lines.extend)
    assert eventually(lambda: _state(lines[0]) in ("", "Z"))


def test_cd_alone_goes_home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path.home().mkdir(parents=True, exist_ok=True)

    async def script(pilot, shown):
        await submit(pilot, shown, "!cd")
        await until(pilot, lambda: "Now in ~." in output_text(shown))
        assert Path.cwd() == Path.home()

    drive(script, PORT)


def test_typing_a_bang_changes_the_input_and_deleting_it_changes_it_back(tmp_path):
    async def script(pilot, shown):
        line = shown.query_one(Input)
        line.value = "!"
        await until(pilot, lambda: line.has_class(shell.TERMINAL_CLASS))
        assert str(line.border_title).startswith("terminal in")
        line.value = ""
        await until(pilot, lambda: not line.has_class(shell.TERMINAL_CLASS))
        assert not line.border_title

    drive(script, PORT)


def test_terminal_commands_stay_out_of_the_activity_log(trip, monkeypatch):
    monkeypatch.chdir(trip.root)

    async def script(pilot, shown):
        await submit(pilot, shown, "!echo hi")
        await until(pilot, lambda: not shown.process and "hi" in output_text(shown))

    before = len(activities(trip))
    drive(script, PORT)
    assert len(activities(trip)) == before


def test_a_second_app_command_right_after_the_probe_finishes_starts_nothing_more(
    monkeypatch, background
):
    class Slow(shell.ShellApp):
        @property
        def launching(self):
            return self.__dict__.get("_launching", False)

        @launching.setter
        def launching(self, value):
            self.__dict__["_launching"] = value
            if not value and threading.current_thread() is not threading.main_thread():
                time.sleep(0.5)

    monkeypatch.setattr(shell, "ShellApp", Slow)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await pilot.pause(0.2)
        await submit(pilot, shown, "/app")
        await pilot.pause(1.5)

    drive(script, PORT)
    assert len(FakeBackground.started) == 1


@pytest.fixture
def other_folder(tmp_path):
    folder = tmp_path / "Party"
    folder.mkdir()
    return folder


@pytest.fixture
def at_a_terminal(monkeypatch):
    monkeypatch.setattr(chat, "at_a_terminal", lambda: True)


def answers_with(monkeypatch, folder):
    asked = []

    def ask():
        asked.append(1)
        if folder is None:
            raise chat.NothingStarted
        return folder

    monkeypatch.setattr(chat, "ask_for_folder", ask)
    return asked


def test_chat_with_a_folder_opens_it_and_asks_nothing(
    claude, at_a_terminal, other_folder, monkeypatch, capsys
):
    asked = answers_with(monkeypatch, None)
    assert shell.start_ai(PORT, folder=other_folder) == 4
    assert asked == []
    assert config().active_folder == other_folder
    assert "Working on" in capsys.readouterr().out


def test_chat_at_a_terminal_with_no_folder_asks_and_opens_the_answer(
    claude, at_a_terminal, other_folder, monkeypatch
):
    asked = answers_with(monkeypatch, other_folder)
    assert shell.start_ai(PORT) == 4
    assert asked == [1]
    assert config().active_folder == other_folder
    assert claude["started"] == [PORT]


def test_ending_the_question_starts_nothing(claude, at_a_terminal, monkeypatch):
    answers_with(monkeypatch, None)
    before = config().active_folder
    assert shell.start_ai(PORT) == 0
    assert claude["kit"] == 0 and claude["started"] == []
    assert config().active_folder == before


def test_chat_with_no_terminal_asks_nothing_and_uses_the_active_folder(
    claude, monkeypatch
):
    asked = answers_with(monkeypatch, None)
    monkeypatch.setattr(chat, "at_a_terminal", lambda: False)
    assert shell.start_ai(PORT) == 4
    assert asked == []


def test_the_pane_that_runs_claude_asks_nothing(claude, at_a_terminal, monkeypatch):
    asked = answers_with(monkeypatch, None)
    assert shell.start_ai(PORT, pane=True) == 4
    assert asked == []


def test_joining_a_running_chat_asks_nothing(
    claude, chat_lock, at_a_terminal, monkeypatch
):
    chat_lock("%3")
    asked = answers_with(monkeypatch, None)
    monkeypatch.setattr(shell.tools, "run_attached", lambda command, cwd, env: 0)
    shell.start_ai(PORT)
    assert asked == []


def test_a_new_folder_says_a_new_project_starts_with_a_scan(
    claude, other_folder, capsys
):
    shell.start_ai(PORT, folder=other_folder)
    assert "New project: Claude starts with a scan." in capsys.readouterr().out


def test_the_tmux_session_carries_the_chosen_folder(claude, other_folder, monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    attached = []
    monkeypatch.setattr(
        shell.tools,
        "run_attached",
        lambda command, cwd, env: attached.append(command) or 0,
    )
    shell.start_ai(PORT, folder=other_folder)
    [command] = attached
    assert command_before_mouse(command)[-4:] == [
        "chat",
        str(other_folder),
        "--port",
        str(PORT),
    ]


def test_ai_from_the_shell_outside_tmux_carries_the_open_folder(
    claude, other_folder, monkeypatch
):
    open_folder(other_folder)
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    attached = []
    monkeypatch.setattr(
        shell.tools,
        "run_attached",
        lambda command, cwd, env: attached.append(command) or 0,
    )
    monkeypatch.setattr(shell, "ShellApp", FakeShell(["ai", None]))
    shell.open_shell(PORT)
    [command] = attached
    assert command_before_mouse(command)[-4:] == [
        "chat",
        str(other_folder.resolve()),
        "--port",
        str(PORT),
    ]


def test_chat_without_claude_code_asks_and_opens_nothing(
    trip, at_a_terminal, other_folder, monkeypatch
):
    monkeypatch.setattr(shell.shutil, "which", lambda name: None)
    asked = answers_with(monkeypatch, other_folder)
    before = config().active_folder
    with pytest.raises(UserError, match="isn't installed"):
        shell.start_ai(PORT)
    with pytest.raises(UserError, match="isn't installed"):
        shell.start_ai(PORT, folder=other_folder)
    assert asked == []
    assert config().active_folder == before


def test_chat_with_another_folder_than_the_running_chat_refuses(
    claude, chat_lock, other_folder, monkeypatch
):
    chat_lock("%3")
    open_folder(other_folder)
    elsewhere = other_folder.parent / "Elsewhere"
    elsewhere.mkdir()
    with pytest.raises(UserError, match="already running on") as refused:
        shell.start_ai(PORT, folder=elsewhere)
    assert "quit it first" in str(refused.value)
    assert config().active_folder == other_folder.resolve()


def test_chat_with_the_folder_of_the_running_chat_joins_it(
    claude, chat_lock, other_folder, monkeypatch
):
    chat_lock("%3")
    open_folder(other_folder)
    monkeypatch.setattr(shell.tools, "run_attached", lambda command, cwd, env: 0)
    assert shell.start_ai(PORT, folder=other_folder) == 0


def command_before_mouse(command):
    return command[: command.index(";")]


def test_the_tmux_session_carries_no_folder_when_none_was_chosen(claude, monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    attached = []
    monkeypatch.setattr(
        shell.tools,
        "run_attached",
        lambda command, cwd, env: attached.append(command) or 0,
    )
    shell.start_ai(PORT)
    [command] = attached
    assert command_before_mouse(command)[-3:] == ["chat", "--port", str(PORT)]


@pytest.fixture
def opened_shells(monkeypatch):
    opened = []
    monkeypatch.setattr(
        shell,
        "open_shell",
        lambda port, mode="manual", *a, **k: (
            opened.append((mode, config().active_folder)) or 0
        ),
    )
    return opened


@pytest.mark.parametrize("args", [[], ["shell"]])
def test_the_shell_asks_for_a_folder_at_a_terminal_and_opens_the_answer(
    at_a_terminal, other_folder, opened_shells, monkeypatch, args
):
    asked = answers_with(monkeypatch, other_folder)
    assert CliRunner().invoke(app, args).exit_code == 0
    assert asked == [1]
    assert opened_shells == [("manual", other_folder)]


def test_the_shell_with_a_folder_opens_it_and_asks_nothing(
    at_a_terminal, other_folder, opened_shells, monkeypatch
):
    asked = answers_with(monkeypatch, None)
    assert CliRunner().invoke(app, ["shell", str(other_folder)]).exit_code == 0
    assert asked == []
    assert opened_shells == [("manual", other_folder)]


def test_ending_the_shells_question_starts_nothing(
    at_a_terminal, opened_shells, monkeypatch
):
    answers_with(monkeypatch, None)
    before = config().active_folder
    for args in ([], ["shell"]):
        assert CliRunner().invoke(app, args).exit_code == 0
    assert opened_shells == []
    assert config().active_folder == before


def test_the_shell_asks_nothing_when_watching(
    at_a_terminal, opened_shells, monkeypatch
):
    asked = answers_with(monkeypatch, None)
    assert CliRunner().invoke(app, ["shell", "--watch"]).exit_code == 0
    assert asked == []
    assert [mode for mode, _ in opened_shells] == ["watch"]


@pytest.mark.parametrize("args", [[], ["shell"]])
def test_the_shell_asks_nothing_while_a_chat_runs(
    at_a_terminal, chat_lock, other_folder, opened_shells, monkeypatch, args
):
    chat_lock("%3")
    asked = answers_with(monkeypatch, other_folder)
    assert CliRunner().invoke(app, args).exit_code == 0
    assert asked == []
    assert len(opened_shells) == 1


@pytest.mark.parametrize("pane", ["%3", None])
def test_the_shell_with_another_folder_is_refused_while_a_chat_runs(
    at_a_terminal, chat_lock, other_folder, opened_shells, pane
):
    chat_lock(pane)
    open_folder(other_folder)
    elsewhere = other_folder.parent / "Elsewhere"
    elsewhere.mkdir()
    result = CliRunner().invoke(app, ["shell", str(elsewhere)])
    assert result.exit_code != 0
    assert "already running on" in result.stderr
    assert opened_shells == []
    assert config().active_folder == other_folder.resolve()


def test_another_folder_is_refused_while_a_chat_runs_with_no_folder_saved(
    at_a_terminal, chat_lock, other_folder, opened_shells
):
    chat_lock("%3")
    result = CliRunner().invoke(app, ["shell", str(other_folder)])
    assert result.exit_code != 0
    assert "already running on another folder" in result.stderr
    assert opened_shells == []


def test_the_json_with_a_folder_puts_it_in_the_tmux_session(other_folder, monkeypatch):
    monkeypatch.setattr(shell.shutil, "which", lambda name: "/bin/tmux")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(other_folder.parent)
    result = CliRunner().invoke(app, ["shell", "--ai", other_folder.name, "--json"])
    assert str(other_folder.resolve()) in json.loads(result.stdout)["tmux"]


def test_watching_with_a_folder_is_refused_before_the_json(other_folder):
    result = CliRunner().invoke(app, ["shell", "--watch", str(other_folder), "--json"])
    assert result.exit_code != 0
    assert "leave out the folder" in result.stderr


def test_watching_refuses_a_folder(at_a_terminal, other_folder, opened_shells):
    result = CliRunner().invoke(app, ["shell", "--watch", str(other_folder)])
    assert result.exit_code != 0
    assert "Fix:" in result.stderr
    assert opened_shells == []


def test_the_shell_asks_nothing_without_a_terminal(opened_shells, monkeypatch):
    asked = answers_with(monkeypatch, None)
    monkeypatch.setattr(chat, "at_a_terminal", lambda: False)
    assert CliRunner().invoke(app, ["shell"]).exit_code == 0
    assert asked == []
    assert len(opened_shells) == 1


def test_shell_json_asks_nothing(at_a_terminal, monkeypatch):
    asked = answers_with(monkeypatch, None)
    assert CliRunner().invoke(app, ["shell", "--json"]).exit_code == 0
    assert asked == []


def test_shell_ai_goes_through_start_ai_with_the_folder(
    at_a_terminal, other_folder, monkeypatch
):
    started = []
    monkeypatch.setattr(
        shell, "start_ai", lambda port, folder=None: started.append(folder) or 0
    )
    assert CliRunner().invoke(app, ["shell", "--ai", str(other_folder)]).exit_code == 0
    assert started == [other_folder]


def test_the_panel_fits_its_trim_again_once_claude_finishes(trip, monkeypatch):
    monkeypatch.setattr(
        shell, "_status_lines", lambda folder, port: ["Trip", "App: not running"]
    )
    monkeypatch.setattr(shell, "_pane_finished", lambda pane: True)
    for number in range(12):
        with recorded(f"step{number}"):
            pass

    async def script(pilot, shown):
        await until(
            pilot, lambda: shown.mode == "manual" and "step" in panel_text(shown)
        )
        await pilot.pause(0.3)
        panel = shown.query_one("#panel")
        assert not shown.has_class("-beside")
        assert panel.region.height >= panel_text(shown).count("\n") + 1 + 2

    drive(script, PORT, "beside", "%7", size=(80, 24))


def test_the_preview_of_a_request_reads_in_the_shell_as_it_is_sent(monkeypatch):
    CliRunner().invoke(app, ["request-tool", "Speed up pmag scan", "--why", "Long"])
    monkeypatch.setenv("PATH", "")

    async def script(pilot, shown):
        await submit(pilot, shown, "/send-request 1")
        await until(pilot, lambda: "To send it:" in output_text(shown))
        text = output_text(shown)
        assert "    Tool request: Speed up pmag scan" in text
        assert "    Speed up pmag scan" in text
        assert "To send it: /send-request 1 --yes" in text

    drive(script, PORT)


class Crashing:
    def __init__(self, outcomes, clock):
        self.outcomes = iter(outcomes)
        self.clock = clock
        self.made = []

    def __call__(self, *args, **options):
        self.made.append((args, options.get("note")))
        return self

    @property
    def _exception(self):
        return self.error

    def run(self):
        ran, self.error, answer = next(self.outcomes)
        self.clock[0] += ran
        return answer


@pytest.fixture
def crashes(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(shell, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def run(*outcomes):
        fake = Crashing(outcomes, clock)
        monkeypatch.setattr(shell, "ShellApp", fake)
        return fake

    return run


def raised(message):
    def inner():
        secret = "a-local-value"  # noqa: F841
        raise RuntimeError(message)

    try:
        inner()
    except RuntimeError as error:
        return error


def test_a_shell_that_crashed_is_logged_and_opened_again_where_it_was(crashes):
    fake = crashes(
        (60, raised("one"), None), (60, raised("two"), None), (5, None, None)
    )
    assert shell.open_shell(PORT, "beside", "%4") == 0
    assert [args[1:3] for args, _ in fake.made] == [("beside", "%4")] * 3
    assert fake.made[0][1] is None
    assert (
        "The shell crashed and opened again. Fix: see ~/.pocketmagpie/shell.log"
        in (fake.made[1][1])
    )
    log = (Path.home() / ".pocketmagpie/shell.log").read_text()
    assert "RuntimeError: one" in log and "in inner" in log
    assert log.index("one") < log.index("two")
    assert "a-local-value" not in log
    assert datetime.fromisoformat(log.splitlines()[0])


def test_a_crash_log_that_cannot_be_written_does_not_stop_the_shell_opening_again(
    crashes, tmp_path
):
    (Path.home() / ".pocketmagpie").mkdir(parents=True)
    (Path.home() / ".pocketmagpie/shell.log").mkdir()
    fake = crashes((60, raised("boom"), None), (5, None, None))
    assert shell.open_shell(PORT) == 0
    assert (
        "The details couldn't be saved. Fix: make ~/.pocketmagpie/shell.log"
        in (fake.made[1][1])
    )


def test_a_shell_that_crashes_at_once_is_not_opened_again(crashes, capsys):
    fake = crashes((3, raised("boom"), None), (1, None, None))
    assert shell.open_shell(PORT) == 1
    assert len(fake.made) == 1
    assert (
        "crashed within 10 seconds of opening. Fix: see ~/.pocketmagpie/shell.log"
        in (capsys.readouterr().out)
    )
    assert "RuntimeError: boom" in (Path.home() / ".pocketmagpie/shell.log").read_text()


def test_closing_the_shell_writes_no_crash_log(crashes):
    crashes((1, None, None))
    assert shell.open_shell(PORT) == 0
    assert not (Path.home() / ".pocketmagpie/shell.log").exists()


def test_a_crash_after_claude_started_from_the_shell_opens_the_shell_beside_it(
    crashes, claude
):
    fake = crashes((60, None, "ai"), (60, raised("boom"), None), (1, None, None))
    shell.open_shell(PORT)
    assert len(fake.made) == 3


class TmuxWindow:
    def __init__(self, session="pocketmagpie-1", panes="1", split_fails=False):
        self.session, self.panes, self.split_fails = session, panes, split_fails
        self.asked = []

    def __call__(self, *args):
        self.asked.append(args)
        if args[0] == "split-window":
            if self.split_fails:
                raise UserError("tmux failed: no space for new pane")
            return "%7"
        return {"#{session_name}": self.session, "#{window_panes}": self.panes}.get(
            args[-1], ""
        )

    @property
    def splits(self):
        return [asked for asked in self.asked if asked[0] == "split-window"]


@pytest.fixture
def joined(monkeypatch, chat_lock, claude):
    chat_lock("%3")
    attached = []
    monkeypatch.setattr(
        shell.tools, "run_attached", lambda command, cwd, env: attached.append(command)
    )

    def with_window(window):
        monkeypatch.setattr(shell.tools, "run_tmux", window)
        return attached

    return with_window


def test_pmag_chat_brings_the_shell_back_beside_a_chat_that_is_alone(joined):
    window = TmuxWindow()
    attached = joined(window)
    shell.start_ai(PORT)
    [split] = window.splits
    assert split[:7] == ("split-window", "-h", "-d", "-l", "35%", "-t", "%3")
    assert split[-5:] == ("shell", "--follow", "%3", "--port", str(PORT))
    assert attached == [["tmux", "attach-session", "-t", "%3"]]


@pytest.mark.parametrize(
    "window",
    [TmuxWindow(session="work"), TmuxWindow(panes="2")],
    ids=["the user's own session", "other panes"],
)
def test_the_shell_is_not_split_where_it_would_be_in_the_way(joined, window):
    attached = joined(window)
    shell.start_ai(PORT)
    assert window.splits == [] and attached


def test_a_split_that_fails_says_why_and_still_joins(joined, capsys):
    attached = joined(TmuxWindow(split_fails=True))
    shell.start_ai(PORT)
    assert "no space for new pane" in capsys.readouterr().out
    assert attached == [["tmux", "attach-session", "-t", "%3"]]


def test_no_chat_running_splits_nothing(claude, monkeypatch):
    window = TmuxWindow()
    monkeypatch.setattr(shell.tools, "run_tmux", window)
    shell.start_ai(PORT)
    assert window.asked == []


def test_the_hidden_follow_option_opens_the_shell_beside_that_pane(monkeypatch):
    opened = []
    monkeypatch.setattr(
        shell, "open_shell", lambda *args, **options: opened.append(args) or 0
    )
    result = CliRunner().invoke(app, ["shell", "--follow", "%3", "--port", "4741"])
    assert result.exit_code == 0
    assert opened == [(4741, "beside", "%3")]
    assert "--follow" not in CliRunner().invoke(app, ["shell", "--help"]).stdout


def test_two_quick_restarts_start_one_app_and_it_stops_on_quit(background, monkeypatch):
    stopped = threading.Event()
    monkeypatch.setattr(chat, "stop_app", lambda port: stopped.wait(0.5) or False)
    stops = []

    class Stoppable(FakeBackground):
        def stop(self):
            stops.append(self)

    Stoppable.started = []
    monkeypatch.setattr(tools, "Detached", Stoppable)

    async def script(pilot, shown):
        await submit(pilot, shown, "/app restart")
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: "The app is restarting." in output_text(shown))
        await until(pilot, lambda: shown.background and not shown.launching)
        assert len(Stoppable.started) == 1

    drive(script, PORT)
    assert len(stops) == 1


def test_a_slow_check_for_the_app_does_not_leave_a_second_app_running_after_a_restart(
    monkeypatch,
):
    monkeypatch.setattr(chat, "stop_app", lambda port: False)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: time.sleep(0.5) or False)
    stops = []

    class Stoppable(FakeBackground):
        def stop(self):
            stops.append(self)

    Stoppable.started = []
    monkeypatch.setattr(chat, "port_in_use", lambda port: False)
    monkeypatch.setattr(tools, "Detached", Stoppable)
    started = []
    real = chat.start_app
    monkeypatch.setattr(
        chat,
        "start_app",
        lambda *a: started.append(real(*a)) or started[-1],
    )

    async def script(pilot, shown):
        await submit(pilot, shown, "/app")
        await pilot.pause(0.1)
        await submit(pilot, shown, "/app restart")
        await until(pilot, lambda: len(started) == 2 and not shown.launching)

    drive(script, PORT)
    deadline = time.monotonic() + 5
    while len(stops) < len(started):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert {id(each) for each in stops} == {id(each) for each in started}


LATE_ACTIVITY = Activity(
    at=datetime.now().astimezone(),
    seconds=1,
    actor="claude",
    command="scan",
    changed={},
    result="ok",
)


@pytest.mark.parametrize(
    ("handler", "late"),
    [
        ("on_note", shell.Note("late")),
        ("on_command_output", shell.CommandOutput(0)),
        (
            "on_refreshed",
            shell.Refreshed(shell.Panel([], []), None, [LATE_ACTIVITY], True),
        ),
    ],
)
def test_a_message_from_a_thread_that_arrives_after_closing_began_is_dropped(
    handler, late
):
    async def script(pilot, shown):
        pass

    shown = drive(script, PORT, "beside", "%9")
    assert not shown.is_running
    getattr(shown, handler)(late)


@pytest.mark.parametrize("command_fails", [False, True])
def test_quitting_stops_both_the_command_and_the_background_app_when_either_fails(
    monkeypatch, command_fails
):
    stopped = []

    def stop_process(process):
        stopped.append(process)
        if command_fails:
            raise UserError("command stuck")

    monkeypatch.setattr(tools, "stop_process", stop_process)

    class Background:
        def stop(self):
            stopped.append("app")
            if not command_fails:
                raise UserError("ps failed")

    async def script(pilot, shown):
        shown.process = "command"
        shown.background = Background()
        shown.exit(None)

    with pytest.raises(UserError):
        drive(script, PORT)
    assert stopped == ["command", "app"]


ERROR = "Traceback: scan failed for clip_01.mov"


def output_cell(shown, text):
    output = shown.query_one("#output", RichLog)
    for row, strip in enumerate(output.lines):
        if text in strip.text:
            return (strip.text.index(text), row - int(output.scroll_offset.y))
    raise AssertionError(f"{text!r} is not shown")


async def mouse(shown, pilot, kind, x, y, dx=0, dy=0, button=1):
    # Posted to the app as a real terminal does. Pilot's own mouse calls skip the app's
    # queue, which hides what a double click selects.
    shown.post_message(kind(None, x, y, dx, dy, button, False, False, False, x, y))
    await pilot.pause(0.02)


async def drag(pilot, shown, *cells, selector="#output"):
    left, top = shown.query_one(selector).region.offset
    points = [(left + x, top + y) for x, y in cells]
    await mouse(shown, pilot, MouseDown, *points[0])
    for (old_x, old_y), (x, y) in itertools.pairwise(points):
        await mouse(shown, pilot, MouseMove, x, y, x - old_x, y - old_y)
    await mouse(shown, pilot, MouseUp, *points[-1])
    await pilot.pause(0.1)


async def written(pilot, shown, *lines):
    await pilot.pause(0.2)
    for line in lines:
        shown.write(line, verbatim=True)
    await pilot.pause(0.2)


def toasts(shown):
    return [each.message for each in shown._notifications]


def test_dragging_over_an_error_copies_exactly_that_text(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, f"before {ERROR} after")
        x, y = output_cell(shown, ERROR)
        await drag(pilot, shown, (x, y), (x + len(ERROR) - 1, y))
        assert copied == [ERROR]
        assert shown.clipboard == ERROR
        assert toasts(shown) == ["Copied."]
        assert shown.mouse_captured is None

    drive(script, PORT)


@pytest.mark.parametrize(
    "line",
    [
        "a" * 200,
        "word " * 40 + "end",
        "{full_row} then the rest",
        "{full_row}      after several spaces",
        "a       {after_a_tab} then the rest",
    ],
)
def test_a_line_wrapped_by_the_pane_is_copied_as_one_line(trip, copied, line):
    async def script(pilot, shown):
        await pilot.pause(0.2)
        output = shown.query_one("#output", RichLog)
        width = output.scrollable_content_region.width
        whole = line.format(full_row="x" * width, after_a_tab="x" * (width - 8))
        await written(pilot, shown, whole.replace("a       ", "a\t"))
        rows = len(output.lines)
        assert rows > 1
        await drag(pilot, shown, (0, 0), (width - 1, rows - 1))
        assert copied == [whole]

    drive(script, PORT, size=(60, 40))


def test_a_long_error_wraps_inside_a_narrow_pane():
    async def script(pilot, shown):
        await written(pilot, shown, f"{ERROR} because the drive is not connected.")
        output = shown.query_one("#output", RichLog)
        width = output.scrollable_content_region.width
        assert max(strip.cell_length for strip in output.lines) <= width

    drive(script, PORT, size=(45, 30))


def test_separate_and_blank_lines_are_copied_as_they_are(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, "first line", "", "", "second line\nthird line")
        await drag(pilot, shown, (0, 0), (60, 4))
        assert copied == ["first line\n\n\nsecond line\nthird line"]

    drive(script, PORT)


def test_dragging_over_the_status_panel_copies_it(trip, copied):
    async def script(pilot, shown):
        await until(pilot, lambda: "Next: /scan" in panel_text(shown))
        await drag(pilot, shown, (2, 1), (6, 1), selector="#panel")
        await mouse(shown, pilot, MouseUp, 9, 20)
        assert copied == [str(trip.root)[:5]]

    drive(script, PORT)


def test_a_click_or_a_second_release_copies_nothing(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        await drag(pilot, shown, (3, 0))
        assert copied == []
        await drag(pilot, shown, (0, 0), (4, 0))
        await mouse(shown, pilot, MouseUp, 9, 20)
        assert copied == ["Trace"]

    drive(script, PORT)


@pytest.mark.parametrize("selector", ["#output", "#panel"])
def test_a_double_click_copies_nothing(trip, copied, selector):
    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        for _ in range(2):
            await drag(pilot, shown, (3, 1), selector=selector)
        assert shown.screen.selections == {}
        assert copied == []

    drive(script, PORT)


LINES = [f"line {number:04}" for number in range(100)]


def test_a_drag_from_the_top_row_copies_the_lines_it_covers(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, *LINES)
        top = int(shown.query_one("#output").scroll_offset.y)
        await drag(pilot, shown, (0, 0), (3, 1), (8, 2))
        await pilot.pause(0.2)
        assert copied == ["\n".join(LINES[top : top + 3])]

    drive(script, PORT)


def test_a_drag_past_the_edge_copies_only_lines_that_are_shown(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, *LINES)
        output = shown.query_one("#output", RichLog)
        output.scroll_to(y=50, animate=False)
        await pilot.pause(0.1)
        height = output.region.height
        await drag(pilot, shown, (8, 1), (3, 0), (0, -2))
        await drag(pilot, shown, (0, height - 2), (3, height - 1), (8, height + 1))
        assert copied == [
            "\n".join(LINES[50:52]),
            "\n".join(LINES[48 + height : 50 + height]),
        ]

    drive(script, PORT)


def test_a_drag_that_ends_on_the_scrollbar_copies_to_the_end_of_that_row(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, *LINES)
        top = int(shown.query_one("#output").scroll_offset.y)
        await drag(pilot, shown, (0, 3), (99, 3))
        assert copied == [LINES[top + 3]]

    drive(script, PORT)


def test_output_that_arrives_during_a_drag_does_not_scroll_it_away(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, *LINES)
        output = shown.query_one("#output", RichLog)
        top, (x, y) = int(output.scroll_offset.y), output.region.offset
        await mouse(shown, pilot, MouseDown, x, y)
        await written(pilot, shown, "one more", "and another")
        await mouse(shown, pilot, MouseMove, x + 8, y, 8)
        await mouse(shown, pilot, MouseUp, x + 8, y)
        await written(pilot, shown, "the last")
        assert copied == [LINES[top]]
        assert output.scroll_offset.y == output.max_scroll_y

    drive(script, PORT)


@pytest.mark.parametrize(
    ("line", "first", "last", "wanted"),
    [
        ("Cafe\u0301 clip", 0, 3, "Cafe\u0301"),
        ("日本語 clip", 2, 5, "本語"),
        ("日本語 clip", 3, 4, "本語"),
    ],
)
def test_accents_and_wide_characters_are_copied_whole(
    trip, copied, line, first, last, wanted
):
    async def script(pilot, shown):
        await written(pilot, shown, line)
        await drag(pilot, shown, (first, 0), (last, 0))
        assert copied == [wanted]

    drive(script, PORT)


def test_lines_dropped_from_a_full_output_do_not_move_the_selection(trip, copied):
    async def script(pilot, shown):
        output = shown.query_one("#output", RichLog)
        output.max_lines = 50
        await written(pilot, shown, *LINES[:60])
        x, y = output.region.x, output.region.y + 5
        wanted = LINES[10 + int(output.scroll_offset.y) + 5]
        await mouse(shown, pilot, MouseDown, x, y)
        await mouse(shown, pilot, MouseMove, x + 8, y, 8)
        await written(pilot, shown, "one more", "and another")
        await mouse(shown, pilot, MouseUp, x + 8, y)
        await pilot.pause(0.1)
        assert copied == [wanted]

    drive(script, PORT)


def test_cutting_nothing_leaves_the_clipboard_alone(copied):
    async def script(pilot, shown):
        await pilot.press("ctrl+x")
        await pilot.pause(0.1)
        assert copied == []

    drive(script, PORT)


def test_the_selected_text_is_highlighted_during_the_drag(trip):
    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        output = shown.query_one("#output", RichLog)

        def backgrounds():
            return [
                segment.style.bgcolor
                for segment in output.render_line(0)
                for _ in segment.text
            ]

        output.focus()
        await pilot.pause(0.1)
        before = backgrounds()
        x, y = output.region.offset
        await mouse(shown, pilot, MouseDown, x + 2, y)
        await mouse(shown, pilot, MouseMove, x + 5, y, 3)
        changed = [
            at for at, colour in enumerate(backgrounds()) if colour != before[at]
        ]
        assert changed == [2, 3, 4, 5]

    drive(script, PORT)


def test_a_drag_let_go_over_another_pane_is_copied_once_and_can_go_on(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, *LINES)
        output = shown.query_one("#output", RichLog)
        x, y = output.region.offset
        top = int(output.scroll_offset.y)
        await mouse(shown, pilot, MouseDown, x + 8, y)
        await mouse(shown, pilot, MouseMove, x, y, -8)
        await until(pilot, lambda: copied)
        assert copied == [LINES[top]]
        await mouse(shown, pilot, MouseMove, x, y + 1, 0, 1)
        await mouse(shown, pilot, MouseUp, x, y + 1)
        await pilot.pause(0.1)
        assert copied[1:] == [LINES[top][8:] + "\n" + LINES[top + 1][:1]]
        await mouse(shown, pilot, MouseDown, x + 8, y)
        await mouse(shown, pilot, MouseMove, x, y, -8)
        await until(pilot, lambda: len(copied) == 3)
        await written(pilot, shown, "one more")
        assert output.scroll_offset.y == output.max_scroll_y
        await mouse(shown, pilot, MouseMove, x + 3, y, 3, button=0)
        await mouse(shown, pilot, MouseUp, x + 3, y)
        await pilot.pause(0.1)
        assert len(copied) == 3

    drive(script, PORT)


def test_a_slow_steady_drag_is_copied_only_at_the_end(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        x, y = shown.query_one("#output").region.offset
        await mouse(shown, pilot, MouseDown, x, y)
        for step in range(1, 5):
            await mouse(shown, pilot, MouseMove, x + step, y, 1)
            await pilot.pause(shell.STILL_DRAG_COPIES_SECONDS / 3)
        assert copied == []
        await mouse(shown, pilot, MouseUp, x + 4, y)
        assert copied == ["Trace"]

    drive(script, PORT)


def test_a_drag_from_the_panel_into_the_output_copies_no_output(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        await drag(pilot, shown, (0, 0), (4, 0))
        x, y = shown.query_one("#output").region.offset
        await mouse(shown, pilot, MouseDown, x + 4, y - 2)
        await mouse(shown, pilot, MouseMove, x + 8, y, 4, 2)
        await mouse(shown, pilot, MouseUp, x + 8, y)
        await pilot.pause(0.1)
        assert not any("back" in text for text in copied[1:])

    drive(script, PORT)


def test_a_click_that_slips_within_its_cell_copies_nothing(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        await drag(pilot, shown, (3, 0), (3, 0))
        assert copied == []
        await drag(pilot, shown, (3, 0), (4, 0), (3, 0))
        assert copied == [ERROR[3]]

    drive(script, PORT)


def test_a_row_scrolled_sideways_copies_what_is_under_the_pointer(trip, copied):
    async def script(pilot, shown):
        await written(pilot, shown, "".join(LINES[:8]))
        output = shown.query_one("#output", RichLog)
        await pilot.resize_terminal(40, 40)
        output.scroll_to(x=9, y=0, animate=False)
        await pilot.pause(0.1)
        await drag(pilot, shown, (0, 0), (8, 0))
        assert copied == [LINES[1]]

    drive(script, PORT)


def test_a_copy_that_fails_is_said_and_not_called_copied(trip, monkeypatch):
    def broken(text):
        raise UserError("Couldn't copy: pbcopy broke.")

    monkeypatch.setattr(tools, "copy_to_mac_clipboard", broken)

    async def script(pilot, shown):
        await written(pilot, shown, ERROR)
        await drag(pilot, shown, (0, 0), (4, 0))
        assert "Couldn't copy: pbcopy broke." in output_text(shown)
        assert toasts(shown) == []

    drive(script, PORT)
