import json
import signal
import socket
import subprocess
import sys
from importlib.metadata import version as package_version

import pytest
from typer.testing import CliRunner

from pocketmagpie import chat, tools
from pocketmagpie.cli import app
from pocketmagpie.state import Folder


@pytest.fixture
def kit(tmp_path, monkeypatch):
    repo = tmp_path / "repo-kit"
    (repo / ".claude").mkdir(parents=True)
    (repo / "CLAUDE.md").write_text("one")
    (repo / ".claude/settings.json").write_text("{}")
    monkeypatch.setattr(chat, "KIT", repo)
    return repo


def run_chat(*args):
    return CliRunner().invoke(app, ["chat", *args])


def test_chat_installs_the_kit_and_says_where(kit, tmp_path):
    result = run_chat("--json")
    answer = json.loads(result.stdout)
    assert answer["kit"] == "~/.pocketmagpie/editor"
    assert answer["updated"] is True
    installed = tmp_path / "home/.pocketmagpie/editor"
    assert (installed / ".claude/settings.json").read_text() == "{}"
    assert (installed / "sheets").is_dir()


def test_a_second_run_with_no_change_does_not_update(kit):
    run_chat("--json")
    assert json.loads(run_chat("--json").stdout)["updated"] is False


def test_changed_files_are_updated_and_removed_ones_deleted_but_sheets_stay(
    kit, tmp_path
):
    run_chat("--json")
    installed = tmp_path / "home/.pocketmagpie/editor"
    (installed / "sheets/a.jpg").write_bytes(b"x")
    (kit / "CLAUDE.md").write_text("two")
    (kit / ".claude/settings.json").unlink()
    assert json.loads(run_chat("--json").stdout)["updated"] is True
    assert (installed / "CLAUDE.md").read_text() == "two"
    assert not (installed / ".claude/settings.json").exists()
    assert (installed / "sheets/a.jpg").read_bytes() == b"x"


def test_a_dry_run_changes_nothing(kit, tmp_path):
    assert "Would update" in run_chat("--dry-run").stdout
    assert not (tmp_path / "home/.pocketmagpie").exists()


class Started:
    def __init__(self):
        self.apps = []
        self.checked = []
        self.claudes = []
        self.events = []
        self.sigint_during_claude = None


@pytest.fixture
def started(kit, tmp_path, monkeypatch):
    seen = Started()

    class FakeApp:
        def __init__(self, command, quiet=False):
            seen.apps.append(command)

        def stop(self):
            seen.events.append("stop")

    def fake_run(command, cwd, env):
        seen.events.append("claude")
        seen.claudes.append((command, cwd, env))
        seen.sigint_during_claude = signal.getsignal(signal.SIGINT)
        return 3

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        chat.shutil, "which", lambda name: "/bin/claude" if name == "claude" else None
    )
    monkeypatch.setattr(chat, "port_in_use", lambda port: seen.checked.append(port))
    monkeypatch.setattr(chat.tools, "Detached", FakeApp)
    monkeypatch.setattr(chat.tools, "run_attached", fake_run)
    return seen


def test_claude_is_started_in_the_kit_with_the_first_message(started, tmp_path):
    result = run_chat()
    assert result.exit_code == 3
    assert "trust" in result.stdout
    [(command, cwd, env)] = started.claudes
    assert command[-1] == chat.FIRST_MESSAGE
    assert command[-2] == "--"
    assert cwd == tmp_path / "home/.pocketmagpie/editor"
    assert env["PMAG_ACTOR"] == "claude"


def test_the_app_starts_on_the_port_given(started):
    run_chat("--port", "5000")
    assert started.apps == [
        [sys.executable, "-m", "pocketmagpie", "app", "--port", "5000"]
    ]
    assert started.checked == [5000]


def test_the_app_runs_in_its_own_session(monkeypatch):
    popen = {}

    class FakeProcess:
        def __init__(self, command, **options):
            popen.update(options, command=command)

        def terminate(self):
            popen["ended"] = ["terminate"]

        def wait(self):
            popen["ended"].append("wait")

    monkeypatch.setattr(tools.subprocess, "Popen", FakeProcess)
    tools.Detached(["pmag"]).stop()
    assert popen["command"] == ["pmag"]
    assert popen["start_new_session"] is True
    assert "env" not in popen
    assert popen["ended"] == ["terminate", "wait"]


def test_the_app_is_stopped_after_claude_exits(started):
    run_chat()
    assert started.events == ["claude", "stop"]


def test_the_app_is_stopped_when_claude_cannot_start(started, monkeypatch):
    def broken(command, cwd, env):
        raise OSError("no")

    monkeypatch.setattr(chat.tools, "run_attached", broken)
    run_chat()
    assert started.events == ["stop"]


def test_a_taken_port_starts_no_app_and_says_so(started, monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    result = run_chat("--port", "5000")
    assert started.apps == []
    assert "http://127.0.0.1:5000" in result.stdout
    assert "already be running" in result.stdout


def test_the_json_gives_the_full_command_and_starts_nothing(started):
    answer = json.loads(run_chat("--json").stdout)
    assert answer["command"] == chat.COMMAND
    assert started.apps == [] and started.claudes == []


def test_a_port_is_in_use_when_something_accepts_connections():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert chat.port_in_use(port) is True
    assert chat.port_in_use(port) is False


def test_a_missing_claude_is_an_error_with_a_fix(kit, monkeypatch):
    monkeypatch.setattr(chat.shutil, "which", lambda name: None)
    result = run_chat()
    assert result.exit_code != 0
    assert "Fix:" in result.stderr


def test_claude_can_not_start_another_session(kit, tmp_path, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    result = run_chat("--json")
    assert result.exit_code != 0
    assert "Fix:" in result.stderr
    assert not (tmp_path / "home/.pocketmagpie/editor").exists()


def test_sheets_are_copied_into_the_kit_for_claude_only(tmp_path, monkeypatch):
    root = tmp_path / "Trip Day"
    sheet = root / ".pocketmagpie/project/sheets/top.jpg"
    sheet.parent.mkdir(parents=True)
    sheet.write_bytes(b"picture")
    folder = Folder(root)
    assert chat.share_sheet(folder, sheet) == sheet
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    copy = chat.share_sheet(folder, sheet)
    assert copy.parent == tmp_path / "home/.pocketmagpie/editor/sheets"
    assert copy.name.startswith("trip-day-") and copy.name.endswith("-top.jpg")
    assert copy.read_bytes() == b"picture"
    (tmp_path / "elsewhere/Trip Day").mkdir(parents=True)
    other = Folder(tmp_path / "elsewhere/Trip Day")
    assert chat.share_sheet(other, sheet) != copy


def test_files_the_kit_did_not_install_under_claude_are_removed(kit, tmp_path):
    run_chat("--json")
    installed = tmp_path / "home/.pocketmagpie/editor"
    for stray in (
        ".claude/skills/x/SKILL.md",
        ".claude/agents/y.md",
        ".claude/settings.local.json",
        "CLAUDE.local.md",
        "sheets/CLAUDE.md",
        "sheets/claude.md",
        ".mcp.json",
    ):
        (installed / stray).parent.mkdir(parents=True, exist_ok=True)
        (installed / stray).write_text("planted")
    (installed / "notes.txt").write_text("mine")
    assert json.loads(run_chat("--json").stdout)["updated"] is True
    assert sorted(
        str(path.relative_to(installed))
        for path in (installed / ".claude").rglob("*")
        if path.is_file()
    ) == [".claude/settings.json"]
    for gone in (
        "CLAUDE.local.md",
        "sheets/CLAUDE.md",
        "sheets/claude.md",
        ".mcp.json",
    ):
        assert not (installed / gone).exists()
    assert (installed / "notes.txt").read_text() == "mine"
    assert json.loads(run_chat("--json").stdout)["updated"] is False


@pytest.mark.parametrize(("kit_has_one", "expected"), [(True, "one"), (False, None)])
def test_a_stray_claude_md_is_replaced_or_removed_to_match_the_kit(
    kit, tmp_path, kit_has_one, expected
):
    if not kit_has_one:
        (kit / "CLAUDE.md").unlink()
    run_chat("--json")
    installed = tmp_path / "home/.pocketmagpie/editor"
    (installed / "CLAUDE.md").write_text("planted")
    run_chat("--json")
    found = installed / "CLAUDE.md"
    assert (found.read_text() if found.exists() else None) == expected


def test_a_dry_run_reports_strays_without_removing_them(kit, tmp_path):
    run_chat("--json")
    stray = tmp_path / "home/.pocketmagpie/editor/.claude/skills/x/SKILL.md"
    stray.parent.mkdir(parents=True)
    stray.write_text("planted")
    assert "Would update" in run_chat("--dry-run").stdout
    assert stray.exists()


def test_a_linked_kit_folder_is_refused_and_left_alone(kit, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "mine.txt").write_text("mine")
    (tmp_path / "home/.pocketmagpie").mkdir(parents=True)
    (tmp_path / "home/.pocketmagpie/editor").symlink_to(elsewhere)
    result = run_chat("--json")
    assert "is a link" in result.stderr
    assert sorted(path.name for path in elsewhere.iterdir()) == ["mine.txt"]


def test_a_file_where_the_sheets_folder_goes_is_an_error_with_a_fix(kit, tmp_path):
    run_chat("--json")
    sheets = tmp_path / "home/.pocketmagpie/editor/sheets"
    sheets.rmdir()
    sheets.write_text("")
    assert "Fix: remove it" in run_chat("--json").stderr


class Order:
    def __init__(self, monkeypatch, returncode=0):
        self.events = []
        self.sigint_when_spawned = None
        self.handlers_while_waiting = {}
        order = self

        class FakeClaude:
            def __init__(self, command, **options):
                order.sigint_when_spawned = signal.getsignal(signal.SIGINT)
                order.command = command
                order.options = options
                self.returncode = returncode

            def wait(self):
                for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                    order.handlers_while_waiting[number] = signal.getsignal(number)
                return self.returncode

        monkeypatch.setattr(tools.subprocess, "Popen", FakeClaude)


def test_claude_is_spawned_before_ctrl_c_is_ignored_and_it_is_restored_after(
    tmp_path, monkeypatch
):
    order = Order(monkeypatch)
    before = signal.getsignal(signal.SIGINT)
    tools.run_attached(["claude"], tmp_path, {})
    assert order.sigint_when_spawned == before
    assert order.handlers_while_waiting[signal.SIGINT] == signal.SIG_IGN
    assert signal.getsignal(signal.SIGINT) == before


def test_handlers_are_restored_when_waiting_fails(tmp_path, monkeypatch):
    Order(monkeypatch)

    def broken(self):
        raise OSError("no")

    monkeypatch.setattr(tools.subprocess.Popen, "wait", broken)
    before = [
        signal.getsignal(n) for n in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
    ]
    with pytest.raises(OSError):
        tools.run_attached(["claude"], tmp_path, {})
    after = [
        signal.getsignal(n) for n in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
    ]
    assert after == before


@pytest.mark.parametrize("number", [signal.SIGHUP, signal.SIGTERM])
def test_closing_the_terminal_or_terminating_raises_so_the_app_is_stopped(
    tmp_path, monkeypatch, number
):
    order = Order(monkeypatch)
    tools.run_attached(["claude"], tmp_path, {})
    with pytest.raises(SystemExit) as stop:
        order.handlers_while_waiting[number](number, None)
    assert stop.value.code == 128 + number


def test_a_claude_killed_by_a_signal_gives_128_plus_the_signal(tmp_path, monkeypatch):
    Order(monkeypatch, returncode=-signal.SIGKILL)
    assert tools.run_attached(["claude"], tmp_path, {}) == 128 + signal.SIGKILL


@pytest.mark.parametrize("code", [0, 1, 3])
def test_the_exit_code_of_claude_is_kept(tmp_path, monkeypatch, code):
    Order(monkeypatch, returncode=code)
    assert tools.run_attached(["claude"], tmp_path, {}) == code


def test_claude_runs_in_the_folder_and_environment_given(tmp_path, monkeypatch):
    order = Order(monkeypatch)
    tools.run_attached(["claude", "x"], tmp_path, {"A": "b"})
    assert order.command == ["claude", "x"]
    assert order.options == {"cwd": tmp_path, "env": {"A": "b"}}


def test_python_dash_m_pocketmagpie_runs_the_cli():
    result = subprocess.run(
        [sys.executable, "-m", "pocketmagpie", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == package_version("pocketmagpie")


def test_a_quiet_app_sends_its_output_nowhere(monkeypatch):
    popen = {}

    class FakeProcess:
        def __init__(self, command, **options):
            popen.update(options)

    monkeypatch.setattr(tools.subprocess, "Popen", FakeProcess)
    tools.Detached(["pmag"], quiet=True)
    assert popen["stdout"] is tools.subprocess.DEVNULL
    assert popen["stderr"] is tools.subprocess.DEVNULL
