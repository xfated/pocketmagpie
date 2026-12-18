import asyncio
import json
import sys

import pytest
from textual.widgets import Input, RichLog, Static
from typer.testing import CliRunner

from pocketmagpie import chat, shell
from pocketmagpie.cli import app
from pocketmagpie.state import open_folder, recorded

PORT = 4747
ECHO = [
    sys.executable,
    "-c",
    "import os, sys; print(sys.argv[1:], os.environ['PMAG_ACTOR'], repr(sys.stdin.read()));"
    + "print('to stderr', file=sys.stderr)",
]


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


def drive(shown, script):
    async def run():
        async with shown.run_test(size=(100, 40)) as pilot:
            await script(pilot)

    asyncio.run(run())


def test_the_panel_says_no_folder_is_open_and_the_fix():
    assert shell.panel_lines(PORT) == ["No folder is open. Fix: /open <path>"]


def test_the_panel_shows_the_folder_next_step_brief_and_app(trip):
    text = "\n".join(shell.panel_lines(PORT))
    assert "Trip" in text
    assert "scan: missing" in text
    assert "Next: pmag scan" in text
    assert "Brief: none yet" in text
    assert "Revision: no cut yet" in text
    assert "App: not running" in text


def test_the_panel_shows_one_error_line_when_state_is_broken(trip, monkeypatch):
    def broken(folder):
        raise ValueError("bad state")

    monkeypatch.setattr(shell.pipeline, "status", broken)
    assert shell.panel_lines(PORT)[1] == "ValueError: bad state"


def test_the_panel_names_who_ran_each_command(trip, monkeypatch):
    with recorded("scan"):
        pass
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    with recorded("status"):
        pass
    lines = shell.panel_lines(PORT)
    assert any(" you: scan (ok)" in line for line in lines)
    assert any(" Claude: status (ok)" in line for line in lines)


@pytest.mark.parametrize(
    ("line", "kind", "says"),
    [
        ("hello", "say", "Use a /command, or /ai"),
        ("/", "say", "Type a command"),
        ("/scan", "run", ""),
        ("/set --fps 30", "run", ""),
        ("/nothing", "say", "not a command"),
        ("/app", "builtin", ""),
        ("/chat", "builtin", ""),
        ("/shell", "say", "pmag shell --watch"),
        ("/set 'x", "say", "quotes"),
    ],
)
def test_a_line_is_routed(line, kind, says):
    found = shell.route(line, {"scan": "", "set": ""})
    assert found.kind == kind
    assert says in found.message


def test_a_command_with_arguments_is_split_like_a_shell():
    assert shell.route('/comment "a b" --at 3', {"comment": ""}).words == [
        "comment",
        "a b",
        "--at",
        "3",
    ]


def test_no_command_that_never_ends_is_run_from_the_shell():
    commands = shell.command_helps()
    assert {"chat", "app", "shell"} <= set(shell.NOT_FROM_SHELL)
    assert "scan" in commands
    assert not set(shell.NOT_FROM_SHELL) & set(shell.help_lines(commands))
    assert not any(line.startswith("/shell ") for line in shell.help_lines(commands))


def test_a_slash_suggests_the_commands_with_their_help():
    found = shell.suggestions("/sc", {"scan": "Index the files.", "set": "Change."})
    assert found == ["/scan  Index the files."]
    assert shell.suggestions("/", {})[0].startswith("/ai  ")
    assert shell.suggestions("scan", {"scan": ""}) == []
    assert shell.suggestions("/scan now", {"scan": ""}) == []


def test_the_shell_runs_pmag_as_a_separate_process():
    assert shell.pmag_command(["scan", "-x"]) == [
        sys.executable,
        "-m",
        "pocketmagpie",
        "scan",
        "-x",
    ]


def test_a_command_streams_into_the_output_with_you_as_actor_and_no_input(
    trip, monkeypatch
):
    monkeypatch.setattr(shell, "pmag_command", lambda args: [*ECHO, *args])
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    shown = shell.ShellApp(PORT)

    async def script(pilot):
        await pilot.pause()
        shown.query_one(Input).value = "/status --json 'a b'"
        await pilot.press("enter")
        await until(
            pilot, lambda: not shown.running and "to stderr" in output_text(shown)
        )
        text = output_text(shown)
        assert "['status', '--json', 'a b'] you-terminal ''" in text
        assert "to stderr" in text
        assert "Trip" in panel_text(shown)

    drive(shown, script)


def test_text_without_a_slash_gets_the_hint():
    shown = shell.ShellApp(PORT)

    async def script(pilot):
        await pilot.pause()
        shown.query_one(Input).value = "hello"
        await pilot.press("enter")
        await pilot.pause()
        assert shell.USE_A_COMMAND in output_text(shown)

    drive(shown, script)


def test_the_arrow_keys_bring_back_earlier_lines():
    shown = shell.ShellApp(PORT)

    async def script(pilot):
        await pilot.pause()
        line = shown.query_one(Input)
        for text in ("one", "two"):
            line.value = text
            await pilot.press("enter")
        await pilot.press("up", "up")
        assert line.value == "one"
        await pilot.press("down", "down")
        assert line.value == ""

    drive(shown, script)


def test_watching_has_no_input_and_shows_new_activity_lines(trip):
    shown = shell.ShellApp(PORT, "watch")

    async def script(pilot):
        await pilot.pause()
        assert not shown.query_one(Input).display
        with recorded("scan"):
            pass
        await until(pilot, lambda: "you: scan (ok)" in output_text(shown))
        assert shell.WATCHING_NOTE in str(shown.query_one("#watching", Static).render())

    drive(shown, script)


def test_the_view_goes_back_to_manual_when_claudes_pane_is_gone(trip, monkeypatch):
    monkeypatch.setattr(shell, "pane_exists", lambda pane: False)
    shown = shell.ShellApp(PORT, "watch", "%7")

    async def script(pilot):
        await until(pilot, lambda: shown.mode == "manual")
        assert shown.query_one(Input).display
        assert "Claude has finished" in output_text(shown)

    drive(shown, script)


def test_a_view_that_follows_no_pane_stays_read_only(trip, monkeypatch):
    monkeypatch.setattr(shell, "pane_exists", lambda pane: pytest.fail("asked"))
    shown = shell.ShellApp(PORT, "watch")

    async def script(pilot):
        await pilot.pause(1.5)
        assert shown.mode == "watch"

    drive(shown, script)


def test_ai_in_the_shell_leaves_the_view_to_start_claude():
    shown = shell.ShellApp(PORT)

    async def script(pilot):
        await pilot.pause()
        shown.query_one(Input).value = "/ai"
        await pilot.press("enter")

    async def run():
        async with shown.run_test() as pilot:
            await script(pilot)
            await pilot.pause()
        assert shown.return_value == "ai"

    asyncio.run(run())


def test_inside_tmux_the_window_is_split_with_claude_on_the_left(tmp_path):
    command = shell.split_command(5000, tmp_path, "%2")
    assert command[:8] == [
        "tmux",
        "split-window",
        "-h",
        "-b",
        "-d",
        "-P",
        "-F",
        "#{pane_id}",
    ]
    assert command[8:12] == ["-t", "%2", "-c", str(tmp_path)]
    assert command[12:] == shell.pmag_command(["chat", "--here", "--port", "5000"])


def test_outside_tmux_a_session_runs_pmag_chat():
    command = shell.session_command(5000)
    assert command[:3] == ["tmux", "new-session", "-s"]
    assert command[4:] == shell.pmag_command(["chat", "--port", "5000"])


@pytest.mark.parametrize(
    ("tmux", "inside", "key"),
    [(False, False, "claude"), (True, False, "tmux"), (True, True, "tmux")],
)
def test_the_plan_names_tmux_or_the_claude_command(monkeypatch, tmux, inside, key):
    monkeypatch.setattr(shell, "has_tmux", lambda: tmux)
    monkeypatch.setattr(shell, "inside_tmux", lambda: inside)
    monkeypatch.setenv("TMUX_PANE", "%1")
    plan = shell.ai_plan(PORT, True, False)
    assert plan["mode"] == "ai"
    assert plan[key]
    assert plan["claude" if key == "tmux" else "tmux"] is None
    if key == "claude":
        assert plan["claude"] == chat.COMMAND
    elif inside:
        assert "split-window" in plan["tmux"]


def test_without_tmux_claude_starts_here_after_saying_how_to_watch(monkeypatch, capsys):
    monkeypatch.setattr(shell, "has_tmux", lambda: False)
    monkeypatch.setattr(shell.chat, "start", lambda port: 4)
    assert shell.start_ai(PORT) == 4
    out = capsys.readouterr().out
    assert "pmag shell --watch" in out
    assert "just setup" in out


def test_the_pane_that_runs_claude_does_not_split(monkeypatch, capsys):
    monkeypatch.setattr(shell.chat, "start", lambda port: 5)
    monkeypatch.setattr(shell, "has_tmux", lambda: pytest.fail("looked for tmux"))
    assert shell.start_ai(PORT, here=True) == 5


def test_pmag_with_no_arguments_prints_help_when_not_at_a_terminal():
    result = CliRunner().invoke(app, [])
    assert result.exit_code == 2
    assert "Usage:" in result.output


def test_pmag_with_no_arguments_opens_the_shell_at_a_terminal(monkeypatch):
    opened = []
    monkeypatch.setattr("pocketmagpie.cli._at_a_terminal", lambda: True)
    monkeypatch.setattr(shell, "open_shell", lambda port: opened.append(port) or 0)
    result = CliRunner().invoke(app, [])
    assert result.exit_code == 0
    assert opened == [4747]


def test_claude_can_not_open_the_shell(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr("pocketmagpie.cli._at_a_terminal", lambda: True)
    monkeypatch.setattr(shell, "open_shell", lambda port: pytest.fail("opened"))
    for args in ([], ["shell"], ["shell", "--json"], ["shell", "--ai"]):
        result = CliRunner().invoke(app, args)
        assert result.exit_code != 0
        assert "Fix:" in result.stderr


def test_the_json_says_what_would_start_and_starts_nothing(monkeypatch):
    monkeypatch.setattr(shell, "has_tmux", lambda: False)
    result = CliRunner().invoke(app, ["shell", "--ai", "--json"])
    assert json.loads(result.stdout) == {
        "mode": "ai",
        "tmux": None,
        "claude": chat.COMMAND,
    }
    result = CliRunner().invoke(app, ["shell", "--watch", "--json"])
    assert json.loads(result.stdout)["mode"] == "watch"
