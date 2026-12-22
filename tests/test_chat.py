import fcntl
import http.server
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import ClassVar

import pytest
from typer.testing import CliRunner

from pocketmagpie import chat, tools
from pocketmagpie import cli as cli_module
from pocketmagpie.cli import app
from pocketmagpie.state import Folder, UserError, config, open_folder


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
        def __init__(self, command, output=None, errors=None):
            seen.apps.append(command)
            seen.output = output
            seen.errors = errors
            port = command[command.index("--port") + 1]
            output.write_text(
                json.dumps({"url": f"http://127.0.0.1:{port}", "opened": True}) + "\n"
            )

        def running(self):
            return True

        def stop(self):
            seen.events.append("stop")

    def fake_run(command, cwd, env):
        seen.events.append("claude")
        seen.claudes.append((command, cwd, env))
        seen.sigint_during_claude = signal.getsignal(signal.SIGINT)
        return 3

    def fake_port_in_use(port):
        seen.checked.append(port)
        return bool(seen.apps)

    monkeypatch.chdir(tmp_path)
    (tmp_path / "Trip").mkdir()
    open_folder(tmp_path / "Trip")
    monkeypatch.setattr(
        chat.shutil, "which", lambda name: "/bin/claude" if name == "claude" else None
    )
    monkeypatch.setattr(chat, "port_in_use", fake_port_in_use)
    monkeypatch.setattr(chat.time, "sleep", lambda seconds: None)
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


@pytest.mark.parametrize(
    ("folder", "name"),
    [
        ("home", "CLAUDE.md"),
        ("home", "CLAUDE.local.md"),
        ("home/.pocketmagpie", "CLAUDE.md"),
        ("home/.pocketmagpie", "CLAUDE.local.md"),
    ],
)
def test_a_claude_md_above_the_kit_stops_chat_before_claude(
    started, tmp_path, folder, name
):
    shown = "~/" + str((tmp_path / folder / name).relative_to(tmp_path / "home"))
    (tmp_path / folder / name).write_text("planted")
    result = run_chat()
    assert result.exit_code != 0
    assert "A CLAUDE.md above the editor kit would add instructions" in result.stderr
    assert f"mv {shown} {shown}.off" in result.stderr
    assert started.claudes == [] and started.apps == []


def test_several_stray_files_are_all_named_and_each_one_is_renamed(started, tmp_path):
    (tmp_path / "home/CLAUDE.md").write_text("planted")
    (tmp_path / "home/.pocketmagpie/CLAUDE.local.md").write_text("planted")
    result = run_chat()
    assert result.exit_code != 0
    assert "CLAUDE.md files above the editor kit" in result.stderr
    assert "~/.pocketmagpie/CLAUDE.local.md, ~/CLAUDE.md" in result.stderr
    assert "rename each one" in result.stderr
    assert started.claudes == []


def test_chat_json_names_a_stray_claude_md_and_installs_nothing(kit, tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home/CLAUDE.md").write_text("planted")
    assert "~/CLAUDE.md" in run_chat("--json").stderr
    assert not (tmp_path / "home/.pocketmagpie/editor").exists()


def test_a_claude_md_beside_the_real_target_of_a_linked_home_is_found(
    started, tmp_path, monkeypatch
):
    real = tmp_path / "real/home"
    real.mkdir(parents=True)
    (real / ".pocketmagpie").mkdir()
    (real / ".pocketmagpie/config.json").write_text(
        (tmp_path / "home/.pocketmagpie/config.json").read_text()
    )
    (tmp_path / "real/CLAUDE.md").write_text("planted")
    (real / "CLAUDE.md").write_text("planted")
    link = tmp_path / "link"
    link.symlink_to(real)
    monkeypatch.setenv("HOME", str(link))
    result = run_chat()
    assert result.exit_code != 0
    assert f"session: ~/CLAUDE.md, {tmp_path / 'real/CLAUDE.md'}." in result.stderr
    assert started.claudes == []


def test_the_walk_up_includes_every_folder_above_the_kit_up_to_the_boundary(
    tmp_path, monkeypatch
):
    (tmp_path / "a").mkdir()
    (tmp_path / "a/CLAUDE.md").write_text("x")
    (tmp_path / "CLAUDE.local.md").write_text("x")
    kit = tmp_path / "a/b/kit"
    kit.mkdir(parents=True)
    assert chat.stray_instructions(kit) == [
        tmp_path / "a/CLAUDE.md",
        tmp_path / "CLAUDE.local.md",
    ]
    monkeypatch.setattr(chat, "STRAY_SEARCH_STOP", tmp_path / "a/b")
    assert chat.stray_instructions(kit) == []


def test_with_no_folder_open_chat_stops_before_claude_and_the_app(started, tmp_path):
    (tmp_path / "home/.pocketmagpie/config.json").unlink()
    result = run_chat()
    assert result.exit_code != 0
    assert "No folder is open. Fix: pmag open <path>" in result.stderr
    assert started.claudes == [] and started.apps == []


def test_a_kit_folder_that_cannot_be_written_says_how_to_make_it_yours(
    kit, monkeypatch
):
    def refused(path, content):
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(chat, "replace_file", refused)
    result = run_chat("--json")
    assert (
        "Can't write to ~/.pocketmagpie: permission denied. Fix: make it yours with "
        "sudo chown -R $USER ~/.pocketmagpie, then run pmag chat again."
        in result.stderr
    )


def test_files_of_your_own_that_the_kit_removes_are_named(started, tmp_path):
    run_chat()
    installed = tmp_path / "home/.pocketmagpie/editor"
    (installed / "CLAUDE.local.md").write_text("mine")
    (installed / "notes.txt").write_text("mine")
    result = run_chat()
    assert (
        "Removed CLAUDE.local.md from the editor kit. Fix: keep your own files "
        "elsewhere." in result.stdout
    )
    assert "notes.txt" not in result.stdout


def test_the_app_starts_on_the_port_given(started):
    run_chat("--port", "5000")
    assert started.apps == [
        [sys.executable, "-m", "pocketmagpie", "app", "--json", "--port", "5000"]
    ]
    assert set(started.checked) == {5000}


def test_an_app_that_already_exited_is_not_signalled_again_by_its_pid(monkeypatch):
    signalled = []
    monkeypatch.setattr(tools, "stop_pid", signalled.append)
    gone = tools.Detached([sys.executable, "-c", "pass"])
    gone._process.wait()
    gone.stop()
    assert signalled == []


def test_the_app_runs_in_its_own_session(monkeypatch):
    popen = {}

    class FakeProcess:
        pid = 77

        def poll(self):
            return None

        def __init__(self, command, **options):
            popen.update(options, command=command, ended=[])

        def wait(self):
            popen["ended"].append("wait")

    monkeypatch.setattr(tools.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(tools, "stop_pid", lambda pid: popen["ended"].append(pid))
    tools.Detached(["pmag"]).stop()
    assert popen["command"] == ["pmag"]
    assert popen["start_new_session"] is True
    assert "env" not in popen
    assert popen["ended"] == [77, "wait"]


def test_an_app_that_ignores_terminate_is_killed_when_the_chat_stops_it(monkeypatch):
    monkeypatch.setattr(tools, "STOP_SECONDS", 0.5)
    ignoring = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"
    hung = tools.Detached([sys.executable, "-c", ignoring])
    time.sleep(1)
    hung.stop()
    assert hung.running() is False


def test_the_app_is_stopped_after_claude_exits(started):
    run_chat()
    assert started.events == ["claude", "stop"]


def test_an_editor_kit_with_no_record_does_not_name_the_files_left_in_it(
    started, tmp_path
):
    installed = tmp_path / "home/.pocketmagpie/editor"
    installed.mkdir(parents=True)
    (installed / "CLAUDE.local.md").write_text("mine")
    result = run_chat()
    assert "CLAUDE.local.md" not in result.stdout
    assert "Removed" not in result.stdout


def test_the_app_is_stopped_when_claude_cannot_start(started, monkeypatch):
    def broken(command, cwd, env):
        raise OSError("no")

    monkeypatch.setattr(chat.tools, "run_attached", broken)
    run_chat()
    assert started.events == ["stop"]


def test_a_port_taken_by_the_app_starts_no_app_and_says_so(started, monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    monkeypatch.setattr(chat, "reopen_page", lambda port: pytest.fail("opened a page"))
    result = run_chat("--port", "5000")
    assert started.apps == []
    assert "http://127.0.0.1:5000" in result.stdout
    assert "already be running" in result.stdout


def test_a_port_taken_by_a_hung_app_says_to_restart_it(started, monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: False)
    monkeypatch.setattr(chat, "hung_app", lambda port: True)
    result = run_chat("--port", "5000")
    assert started.apps == []
    assert "isn't answering. Fix: pmag app --restart" in result.stdout


def test_a_port_taken_by_another_program_says_how_to_choose_another(
    started, monkeypatch
):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: False)
    monkeypatch.setattr(chat, "hung_app", lambda port: False)
    result = run_chat("--port", "5000")
    assert started.apps == []
    assert (
        "Something is already using port 5000, so the app didn't start. "
        "Fix: if it isn't PocketMagpie, quit and run pmag chat --port <number>."
        in result.stdout
    )


@pytest.mark.parametrize(
    ("page", "ours"), [(b"<title>PocketMagpie</title>", True), (b"<title>Other", False)]
)
def test_the_app_is_told_apart_from_another_program_by_its_page(page, ours):
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *args):
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Page) as server:
        threading.Thread(target=server.handle_request, daemon=True).start()
        assert chat.is_pocketmagpie(server.server_address[1]) is ours


def test_something_that_does_not_answer_like_a_web_server_is_not_the_app():
    def answer_like_ssh(server):
        connection, _ = server.accept()
        with connection:
            connection.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")

    with socket.create_server(("127.0.0.1", 0)) as server:
        threading.Thread(target=answer_like_ssh, args=[server], daemon=True).start()
        assert chat.is_pocketmagpie(server.getsockname()[1]) is False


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
    strays = (
        ".claude/skills/x/SKILL.md",
        ".claude/agents/y.md",
        ".claude/settings.local.json",
        "CLAUDE.local.md",
        "sheets/CLAUDE.md",
        "sheets/claude.md",
        "sheets/.claude/skills/x/SKILL.md",
        ".mcp.json",
    )
    for stray in strays:
        (installed / stray).parent.mkdir(parents=True, exist_ok=True)
        (installed / stray).write_text("planted")
    (installed / "notes.txt").write_text("mine")
    assert json.loads(run_chat("--json").stdout)["updated"] is True
    assert [stray for stray in strays if (installed / stray).exists()] == []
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


def test_the_app_start_line_and_errors_go_to_files(monkeypatch, tmp_path):
    popen = {}

    class FakeProcess:
        def __init__(self, command, **options):
            popen.update(options)

    monkeypatch.setattr(tools.subprocess, "Popen", FakeProcess)
    tools.Detached(
        ["pmag"], output=tmp_path / "sub/start.json", errors=tmp_path / "sub/app.log"
    )
    assert popen["stdout"].name == str(tmp_path / "sub/start.json")
    assert popen["stderr"].name == str(tmp_path / "sub/app.log")


def test_the_chat_keeps_the_app_errors_in_the_app_log(started, tmp_path):
    run_chat()
    assert started.errors == tmp_path / "home/.pocketmagpie/app.log"


def test_the_app_waits_longer_than_the_browser_can_take_to_open():
    assert chat.APP_START_SECONDS > 2 * tools.BROWSER_OPEN_SECONDS


def lock_file(tmp_path):
    return tmp_path / "home/.pocketmagpie/chat.json"


def hold_lock(tmp_path, pane="%3", content=None):
    path = lock_file(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX)
    os.write(
        fd,
        (content or json.dumps({"pid": os.getpid(), "pane": pane})).encode(),
    )
    return fd


def can_lock(tmp_path):
    fd = os.open(lock_file(tmp_path), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


class SilentApp:
    alive = True

    def __init__(self, command, output=None, errors=None):
        self.stopped = False

    def running(self):
        return self.alive

    def stop(self):
        self.stopped = True


def test_the_app_line_is_printed_before_claude_starts(started, monkeypatch):
    monkeypatch.setattr(chat.tools, "run_attached", lambda *args: print("CLAUDE") or 0)
    out = run_chat("--port", "5000").stdout
    assert out.index("trust") < out.index("PocketMagpie is at http://127.0.0.1:5000")
    assert out.index("PocketMagpie is at") < out.index("CLAUDE")


@pytest.mark.parametrize("alive", [True, False])
def test_an_app_that_does_not_answer_is_reported_and_claude_still_starts(
    started, monkeypatch, alive
):
    class QuietApp(SilentApp):
        pass

    QuietApp.alive = alive
    monkeypatch.setattr(chat.tools, "Detached", QuietApp)
    waited = []
    monkeypatch.setattr(chat.time, "sleep", waited.append)
    result = run_chat()
    assert (
        "The app didn't start. Fix: see ~/.pocketmagpie/app.log, "
        "or run pmag app in another terminal." in result.stdout
    )
    assert (sum(waited) == pytest.approx(chat.APP_START_SECONDS)) is alive
    assert len(started.claudes) == 1


def test_a_browser_that_did_not_open_is_said_before_claude_starts(started, monkeypatch):
    class NoBrowserApp(SilentApp):
        def __init__(self, command, output=None, errors=None):
            output.write_text('{"url": "http://127.0.0.1:5000", "opened": false}\n')

    monkeypatch.setattr(chat.tools, "Detached", NoBrowserApp)
    monkeypatch.setattr(chat.tools, "run_attached", lambda *args: print("CLAUDE") or 0)
    out = run_chat("--port", "5000").stdout
    assert chat.no_browser_note("http://127.0.0.1:5000") in out
    assert out.index("PocketMagpie is at") < out.index("Couldn't open")
    assert out.index("Couldn't open") < out.index("CLAUDE")


def test_the_app_stop_failing_still_releases_the_lock(started, tmp_path, monkeypatch):
    class BrokenStop(SilentApp):
        def __init__(self, command, output=None, errors=None):
            output.write_text('{"url": "http://x", "opened": true}\n')

        def stop(self):
            raise OSError("no")

    monkeypatch.setattr(chat.tools, "Detached", BrokenStop)
    run_chat()
    assert can_lock(tmp_path)


def test_a_lock_error_that_is_not_contention_is_not_called_a_running_chat(
    started, monkeypatch
):
    def broken(fd, how):
        raise OSError("no locks here")

    monkeypatch.setattr(chat.fcntl, "flock", broken)
    result = run_chat()
    assert "already running" not in result.stderr
    assert started.claudes == []


def test_a_chat_outside_tmux_has_no_pane(started, monkeypatch):
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("TMUX_PANE", "%3")
    seen = []
    monkeypatch.setattr(
        chat.tools, "run_attached", lambda *a: seen.append(chat.running_chat()) or 0
    )
    run_chat()
    assert seen[0].pane is None


def test_the_chat_is_locked_and_named_while_claude_runs_and_free_after(
    started, tmp_path, monkeypatch
):
    seen = {}
    monkeypatch.setenv("TMUX", "/tmp/tmux")
    monkeypatch.setenv("TMUX_PANE", "%3")

    def fake_run(command, cwd, env):
        seen["free"] = can_lock(tmp_path)
        seen["running"] = chat.running_chat()
        return 0

    monkeypatch.setattr(chat.tools, "run_attached", fake_run)
    before = datetime.now(UTC)
    run_chat()
    assert seen["free"] is False
    assert (seen["running"].pid, seen["running"].pane) == (os.getpid(), "%3")
    assert before <= seen["running"].started <= datetime.now(UTC)
    assert can_lock(tmp_path)
    assert chat.running_chat() is None


def test_the_lock_is_released_when_claude_cannot_start(started, tmp_path, monkeypatch):
    def broken(command, cwd, env):
        raise OSError("no")

    monkeypatch.setattr(chat.tools, "run_attached", broken)
    run_chat()
    assert can_lock(tmp_path)


def test_a_chat_that_ended_without_cleanup_is_not_running_and_its_file_stays(
    started, tmp_path
):
    lock_file(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    lock_file(tmp_path).write_text(json.dumps({"pid": 1, "pane": "%3"}))
    assert chat.running_chat() is None
    assert lock_file(tmp_path).exists()
    assert run_chat().exit_code == 3
    assert len(started.claudes) == 1


def test_a_locked_file_with_nothing_in_it_is_a_running_chat_with_no_pane(tmp_path):
    fd = hold_lock(tmp_path, content=" ")
    os.ftruncate(fd, 0)
    try:
        assert chat.running_chat() == chat.RunningChat(pid=0, pane=None)
    finally:
        os.close(fd)


def test_a_locked_file_that_cannot_be_read_is_a_running_chat_with_no_pane(tmp_path):
    fd = hold_lock(tmp_path, content="not json")
    try:
        assert chat.running_chat().pane is None
    finally:
        os.close(fd)


def test_a_running_chat_starts_nothing(started, tmp_path):
    fd = hold_lock(tmp_path, pane=None)
    try:
        result = run_chat()
    finally:
        os.close(fd)
    assert result.exit_code != 0
    assert "already running in another terminal. Fix:" in result.stderr
    assert started.claudes == [] and started.apps == []


def test_the_json_says_what_is_running(kit, tmp_path):
    assert json.loads(run_chat("--json").stdout)["running"] is None
    fd = hold_lock(tmp_path)
    try:
        assert json.loads(run_chat("--json").stdout)["running"] == {
            "pid": os.getpid(),
            "pane": "%3",
            "started": None,
        }
    finally:
        os.close(fd)


def test_the_json_of_chat_and_shell_says_when_the_running_chat_started(kit):
    with chat.chat_lock():
        for command in (["chat", "--json"], ["shell", "--ai", "--json"]):
            result = CliRunner().invoke(app, command)
            assert json.loads(result.stdout)["running"]["started"]


KEY = "secret-key-for-the-test"


@pytest.fixture
def served(monkeypatch):
    from pocketmagpie import server

    ran = []

    class FakeServer:
        def run(self, sockets):
            ran.append(sockets)
            sockets[0].close()

    monkeypatch.setattr(server, "create", lambda listener, key: FakeServer())
    monkeypatch.setattr(cli_module.secrets, "token_urlsafe", lambda size: KEY)
    return ran


def test_the_app_keeps_serving_when_no_browser_opens(served, monkeypatch):
    monkeypatch.setattr(cli_module, "open_page", lambda url: False)
    result = CliRunner().invoke(app, ["app", "--port", "4798"])
    assert result.exit_code == 0
    assert len(served) == 1
    assert (
        "Couldn't open a browser. Open http://127.0.0.1:4798 yourself" in result.stdout
    )


@pytest.mark.parametrize("opened", [True, False])
def test_the_app_json_says_whether_the_browser_opened(served, monkeypatch, opened):
    monkeypatch.setattr(cli_module, "open_page", lambda url: opened)
    result = CliRunner().invoke(app, ["app", "--port", "4796", "--json"])
    assert json.loads(result.stdout.splitlines()[-1])["opened"] is opened


@pytest.mark.parametrize("args", [[], ["--json"]])
def test_the_key_goes_only_to_the_page_that_opens(served, monkeypatch, args):
    opened = []
    monkeypatch.setattr(
        cli_module, "open_page", lambda url: opened.append(url) or False
    )
    result = CliRunner().invoke(app, ["app", "--port", "4795", *args])
    assert opened[0].endswith(f"/#key={KEY}")
    assert KEY not in result.stdout and KEY not in result.stderr


class Answering(http.server.BaseHTTPRequestHandler):
    status = 200
    body = b'{"opened": true}'
    asked: ClassVar[list] = []

    def do_POST(self):
        self.asked.append((self.path, self.headers["Origin"], self.headers["Host"]))
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args):
        pass


def answering(**fields):
    handler = type("Handler", (Answering,), {"asked": [], **fields})
    found = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=found.handle_request, daemon=True).start()
    return found, handler


@pytest.mark.parametrize(
    ("fields", "result"),
    [
        ({}, True),
        ({"body": b'{"opened": false}'}, False),
        ({"status": 403, "body": b'{"error": "Refused"}'}, None),
        ({"body": b"<html>"}, None),
    ],
    ids=["opened", "no browser", "older app refuses", "not the app"],
)
def test_the_page_is_asked_for_again_as_this_apps_own_origin(fields, result):
    with answering(**fields)[0] as found:
        port = found.server_address[1]
        assert chat.reopen_page(port) is result
    handler = found.RequestHandlerClass
    origin = f"http://127.0.0.1:{port}"
    assert handler.asked == [("/api/page", origin, f"127.0.0.1:{port}")]


def test_a_page_asked_of_nothing_answers_none():
    with socket.create_server(("127.0.0.1", 0)) as closed:
        port = closed.getsockname()[1]
    assert chat.reopen_page(port) is None


@pytest.mark.parametrize(
    ("answer", "says"),
    [
        (True, "Opened the page again at http://127.0.0.1:5000."),
        (False, "Couldn't open a browser. Open http://127.0.0.1:5000 yourself"),
    ],
)
def test_the_note_says_what_happened_to_the_page(monkeypatch, answer, says):
    monkeypatch.setattr(chat, "reopen_page", lambda port: answer)
    found = chat.reopen(5000, "/app restart")
    assert (found.url, found.opened) == ("http://127.0.0.1:5000", answer)
    assert says in found.note


def test_an_app_that_does_not_open_its_page_says_to_restart_it(monkeypatch):
    monkeypatch.setattr(chat, "reopen_page", lambda port: None)
    with pytest.raises(UserError, match="didn't open its page. Fix: /app restart"):
        chat.reopen(5000, "/app restart")


APP_COMMAND = "/venv/bin/python -m pocketmagpie app --json --port 5000"
IGNORES_TERMINATE = (
    "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "print('ready', flush=True); time.sleep(60)"
)


@pytest.fixture
def listening_app(monkeypatch):
    started = []

    def run(
        code="print('ready', flush=True); import time; time.sleep(60)",
        command=APP_COMMAND,
    ):
        child = subprocess.Popen(
            [sys.executable, "-c", code], stdout=subprocess.PIPE, text=True
        )
        started.append(child)
        child.stdout.readline()
        monkeypatch.setattr(tools, "listening_pids", lambda port: [child.pid])
        monkeypatch.setattr(tools, "command_of", lambda pid: command)
        return child

    yield run
    for child in started:
        child.kill()
        child.wait()
        child.stdout.close()


@pytest.mark.parametrize(
    ("code", "signal_number"),
    [
        ("print('ready', flush=True); import time; time.sleep(60)", signal.SIGTERM),
        (IGNORES_TERMINATE, signal.SIGKILL),
    ],
    ids=["terminate", "ignores terminate"],
)
def test_the_app_on_a_port_is_stopped_even_when_nothing_reaps_it(
    listening_app, monkeypatch, code, signal_number
):
    monkeypatch.setattr(tools, "STOP_SECONDS", 1)
    child = listening_app(code)
    started = time.monotonic()
    assert chat.stop_app(5000) is True
    assert time.monotonic() - started < 0.5 + (
        1 if signal_number == signal.SIGKILL else 0
    )
    assert child.wait(timeout=5) == -signal_number


def test_nothing_on_the_port_stops_nothing(monkeypatch):
    monkeypatch.setattr(tools, "listening_pids", lambda port: [])
    assert chat.stop_app(5000) is False


@pytest.mark.parametrize(
    "command",
    [
        "/usr/bin/python -m http.server 5000",
        "ssh -L 5000:x y",
        "",
        '/usr/bin/python -m http.server --directory "x/pmag app"',
        "/usr/bin/python /s/serve.py /s/pmag app",
        "/usr/bin/vim /x/pmag app",
        "node /srv/s.js /y/pmag app",
        "/venv/bin/pmag chat",
        "/Users/A B/.venv/bin/python -m pocketmagpie app",
    ],
)
def test_another_program_on_the_port_is_never_stopped(listening_app, command):
    child = listening_app(command=command)
    with pytest.raises(
        UserError, match="isn't the PocketMagpie app. Fix: .*pmag shell --port"
    ):
        chat.stop_app(5000)
    assert child.poll() is None


@pytest.mark.parametrize(
    "command",
    [
        "/venv/bin/python -m pocketmagpie app --json --port 4747",
        "/venv/bin/python3.12 -m pocketmagpie app",
        "/venv/bin/python /venv/bin/pmag app",
        "/venv/bin/python /venv/bin/pocketmagpie app --port 5000",
        "python -m pocketmagpie app",
        "/opt/homebrew/Cellar/python@3.12/3.12.1/Frameworks/Python.framework/Versions/3.12/Resources/Python.app/Contents/MacOS/Python -m pocketmagpie app --json",
    ],
)
def test_the_app_is_known_by_how_it_was_started(listening_app, command):
    child = listening_app(command=command)
    assert chat.stop_app(5000) is True
    assert child.wait(timeout=5)


def test_the_pids_come_from_lsof_for_that_port(monkeypatch):
    asked = []

    def run(command, **options):
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, "12\n34\n", "")

    monkeypatch.setattr(tools.subprocess, "run", run)
    assert tools.listening_pids(5000) == [12, 34]
    assert asked == [["lsof", "-nP", "-iTCP:5000", "-sTCP:LISTEN", "-t"]]


@pytest.mark.parametrize(
    ("outcomes", "tried", "opened"),
    [
        ([True], ["chrome"], True),
        ([False, True], ["chrome", None], True),
        ([False, False], ["chrome", None], False),
    ],
    ids=["chrome", "default browser", "none"],
)
def test_the_default_browser_is_the_fallback_when_chrome_fails(
    monkeypatch, outcomes, tried, opened
):
    attempts = []
    answers = iter(outcomes)
    monkeypatch.setattr(tools, "_browsers", lambda: ["chrome", None])
    monkeypatch.setattr(
        tools,
        "_opened_by",
        lambda url, browser: attempts.append(browser) or next(answers),
    )
    assert tools.open_page("http://x/#key=k") is opened
    assert attempts == tried


def test_the_page_address_is_never_an_argument_of_a_program(monkeypatch):
    monkeypatch.setattr(tools, "_browsers", lambda: [None])
    monkeypatch.setattr(tools, "_opened_by", lambda url, browser: True)
    monkeypatch.setattr(
        tools.subprocess, "Popen", lambda *a, **o: pytest.fail("started a program")
    )
    assert tools.open_page("http://x/#key=k") is True


class Terminal:
    def __init__(self, tty, interrupt=None):
        self.tty = tty
        self.interrupt = interrupt
        self.reads = 0

    def isatty(self):
        return self.tty

    def readline(self):
        self.reads += 1
        if self.interrupt:
            raise self.interrupt
        return "\n"


def run_start(monkeypatch, code, terminal, wait="Press Enter to close."):
    monkeypatch.setattr(chat.tools, "run_attached", lambda *a: code)
    monkeypatch.setattr(chat.sys, "stdin", terminal)
    return chat.start(4793, wait)


@pytest.mark.parametrize(
    ("code", "tty", "waits"),
    [(1, True, True), (0, True, False), (143, True, False), (1, False, False)],
)
def test_the_chat_waits_for_enter_only_when_asked_and_claude_failed(
    started, monkeypatch, capsys, code, tty, waits
):
    terminal = Terminal(tty)
    assert run_start(monkeypatch, code, terminal) == code
    assert terminal.reads == waits
    fix = (
        "Fix: if it says you're not signed in, run claude once to sign in, then /ai. "
        "Press Enter to close."
    )
    assert (fix in capsys.readouterr().out) == waits


def test_the_chat_asked_not_to_wait_says_how_to_retry_and_reads_nothing(
    started, monkeypatch, capsys
):
    terminal = Terminal(True)
    assert run_start(monkeypatch, 1, terminal, wait=None) == 1
    assert terminal.reads == 0
    assert "run claude once to sign in, then pmag chat." in capsys.readouterr().out


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, EOFError])
def test_ctrl_c_or_end_of_input_closes_the_wait_like_enter(
    started, monkeypatch, interrupt
):
    terminal = Terminal(True, interrupt)
    assert run_start(monkeypatch, 2, terminal) == 2
    assert terminal.reads == 1


def test_closing_the_pane_during_the_wait_exits_with_the_code_of_claude(
    started, monkeypatch
):
    class Closed(Terminal):
        def readline(self):
            os.kill(os.getpid(), signal.SIGHUP)

    before = signal.getsignal(signal.SIGHUP)
    with pytest.raises(SystemExit) as stopped:
        run_start(monkeypatch, 2, Closed(True))
    assert stopped.value.code == 2
    assert signal.getsignal(signal.SIGHUP) is before


@pytest.fixture
def typed(monkeypatch):
    answers = []
    shown = []

    def fake_input(prompt=""):
        shown.append(prompt)
        answer = answers.pop(0)
        if answer is EOFError or answer is KeyboardInterrupt:
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", fake_input)
    return answers


@pytest.fixture
def two_folders(tmp_path):
    first, second = tmp_path / "hotairballoon", tmp_path / "party"
    first.mkdir()
    second.mkdir()
    (second / "a.mov").write_bytes(b"x")
    open_folder(second)
    open_folder(first)
    return first, second


def test_the_question_lists_recent_folders_newest_first_with_clip_counts(
    typed, two_folders, capsys
):
    typed.append("2")
    ask = chat.ask_for_folder()
    out = capsys.readouterr().out
    assert ask == two_folders[1]
    assert out.index("1  ") < out.index("2  ")
    assert "hotairballoon" in out.split("2  ")[0]
    assert "not scanned" in out
    assert "Type a number, or a folder path (Tab completes):" in out


def test_a_path_is_picked_by_typing_it(typed, tmp_path):
    (tmp_path / "Trip2").mkdir()
    typed.append(str(tmp_path / "Trip2"))
    assert chat.ask_for_folder() == tmp_path / "Trip2"


def test_with_no_recent_folders_the_question_asks_for_a_path(typed, tmp_path, capsys):
    typed.append(str(tmp_path))
    chat.ask_for_folder()
    assert "Type a folder path (Tab completes):" in capsys.readouterr().out


def test_recent_folders_that_are_gone_are_not_offered(typed, two_folders, capsys):
    two_folders[1].rename(two_folders[1].with_name("moved"))
    typed.append("1")
    assert chat.ask_for_folder() == two_folders[0]
    assert "party" not in capsys.readouterr().out


def test_an_empty_answer_and_then_a_bad_path_ask_again(typed, tmp_path, capsys):
    typed.extend(["", "/no/such/folder", "9", str(tmp_path)])
    assert chat.ask_for_folder() == tmp_path
    out = capsys.readouterr().out
    assert "is not a folder" in out


def test_a_home_folder_of_an_unknown_user_asks_again(typed, tmp_path, capsys):
    typed.extend(["~nosuchuserxx/clips", str(tmp_path)])
    assert chat.ask_for_folder() == tmp_path
    assert (
        "There is no such home folder: ~nosuchuserxx/clips" in capsys.readouterr().out
    )


def test_a_loop_of_links_asks_again(typed, tmp_path, capsys):
    (tmp_path / "a").symlink_to(tmp_path / "b")
    (tmp_path / "b").symlink_to(tmp_path / "a")
    typed.extend([str(tmp_path / "a"), str(tmp_path)])
    assert chat.ask_for_folder() == tmp_path
    out = capsys.readouterr().out
    assert f"Can't open {tmp_path / 'a'}" in out
    assert "home folder" not in out


def test_ctrl_c_and_ctrl_d_say_nothing_started(typed, capsys):
    for stop in (EOFError, KeyboardInterrupt):
        typed.append(stop)
        with pytest.raises(chat.NothingStarted):
            chat.ask_for_folder()
    assert capsys.readouterr().out.count("Nothing started.") == 2


def test_chat_at_a_terminal_asks_and_ctrl_d_starts_nothing(started, typed, monkeypatch):
    monkeypatch.setattr(chat, "at_a_terminal", lambda: True)
    typed.append(EOFError)
    result = run_chat()
    assert result.exit_code == 0
    assert "Nothing started." in result.stdout
    assert started.claudes == [] and started.apps == []


def test_chat_with_a_folder_works_there_and_asks_nothing(
    started, typed, tmp_path, monkeypatch
):
    monkeypatch.setattr(chat, "at_a_terminal", lambda: True)
    (tmp_path / "Other").mkdir()
    result = run_chat(str(tmp_path / "Other"))
    assert result.exit_code == 3
    assert "Working on" in result.stdout
    assert Folder(tmp_path / "Other").root == config().active_folder


def test_a_folder_that_is_not_one_stops_chat_before_claude(started, tmp_path):
    result = run_chat(str(tmp_path / "missing"))
    assert result.exit_code != 0
    assert "not a folder" in result.stderr
    assert started.claudes == []


@pytest.fixture
def locked(two_folders, monkeypatch):
    real = chat.Folder

    def folder(path):
        if Path(path).name == "party":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(chat, "Folder", folder)
    return two_folders[1]


def test_an_unreadable_recent_folder_is_not_offered(typed, locked, capsys):
    typed.append("1")
    assert chat.ask_for_folder() == locked.parent / "hotairballoon"
    assert "party" not in capsys.readouterr().out


def test_an_unreadable_typed_folder_says_so_and_asks_again(
    typed, locked, tmp_path, capsys
):
    typed.extend([str(locked), str(tmp_path)])
    assert chat.ask_for_folder() == tmp_path
    assert "You can't read" in capsys.readouterr().out


def test_a_typed_path_that_cannot_be_looked_at_says_so_and_asks_again(
    typed, tmp_path, monkeypatch, capsys
):
    real = Path.exists

    def exists(path):
        if path.name == "clips":
            raise PermissionError(13, "Permission denied")
        return real(path)

    monkeypatch.setattr(Path, "exists", exists)
    typed.extend([str(tmp_path / "sealed" / "clips"), str(tmp_path)])
    assert chat.ask_for_folder() == tmp_path
    assert "can't read" in capsys.readouterr().out


def test_a_folder_whose_clips_cannot_be_counted_says_so(
    typed, two_folders, monkeypatch, capsys
):
    def refused(folder):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(chat, "scanned_videos", refused)
    typed.append("1")
    chat.ask_for_folder()
    assert "can't read" in capsys.readouterr().out


def test_a_superscript_digit_is_not_a_number(typed, tmp_path, capsys):
    typed.extend(["\u00b2", str(tmp_path)])
    assert chat.ask_for_folder() == tmp_path
    assert "is not a folder" in capsys.readouterr().out


def test_a_path_dragged_in_with_escaped_spaces_is_found(typed, tmp_path):
    (tmp_path / "My Clips").mkdir()
    typed.append(str(tmp_path / "My Clips").replace(" ", "\\ "))
    assert chat.ask_for_folder() == tmp_path / "My Clips"


def test_a_quoted_path_is_found(typed, tmp_path):
    (tmp_path / "My Clips").mkdir()
    typed.append(f"'{tmp_path / 'My Clips'}'")
    assert chat.ask_for_folder() == tmp_path / "My Clips"


def test_the_app_that_runs_is_asked_to_open_its_page_again(monkeypatch):
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    monkeypatch.setattr(chat, "reopen_page", lambda port: True)
    result = CliRunner().invoke(app, ["app", "--port", "4794"])
    assert result.exit_code == 0
    assert "Opened the page again at http://127.0.0.1:4794." in result.stdout


def test_the_app_json_that_runs_gives_the_url_and_whether_the_page_opened(monkeypatch):
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    monkeypatch.setattr(chat, "reopen_page", lambda port: False)
    result = CliRunner().invoke(app, ["app", "--port", "4794", "--json"])
    assert json.loads(result.stdout) == {
        "url": "http://127.0.0.1:4794",
        "opened": False,
    }


def test_an_app_that_runs_but_does_not_answer_says_to_restart_it(monkeypatch):
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: True)
    monkeypatch.setattr(chat, "reopen_page", lambda port: None)
    result = CliRunner().invoke(app, ["app", "--port", "4794"])
    assert result.exit_code == 1
    assert "didn't open its page. Fix: pmag app --restart" in result.stderr


def test_an_app_that_hangs_says_it_is_not_answering_and_how_to_restart_it(monkeypatch):
    monkeypatch.setattr(chat, "port_in_use", lambda port: True)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: False)
    monkeypatch.setattr(chat, "hung_app", lambda port: True)
    result = CliRunner().invoke(app, ["app", "--port", "4794"])
    assert result.exit_code == 1
    assert "isn't answering. Fix: pmag app --restart" in result.stderr


def test_restart_stops_the_app_on_the_port_then_starts_it(served, monkeypatch):
    stopped = []
    monkeypatch.setattr(chat, "stop_app", lambda port: stopped.append(port) or True)
    monkeypatch.setattr(cli_module, "open_page", lambda url: True)
    monkeypatch.setattr(chat, "is_pocketmagpie", lambda port: pytest.fail("reopened"))
    result = CliRunner().invoke(app, ["app", "--port", "4793", "--restart"])
    assert result.exit_code == 0
    assert stopped == [4793] and len(served) == 1
    assert "Stopped the app at http://127.0.0.1:4793." in result.stdout


def test_restart_with_nothing_running_just_starts(served, monkeypatch):
    monkeypatch.setattr(chat, "stop_app", lambda port: False)
    monkeypatch.setattr(cli_module, "open_page", lambda url: True)
    result = CliRunner().invoke(app, ["app", "--port", "4793", "--restart", "--json"])
    assert result.exit_code == 0 and len(served) == 1
    assert json.loads(result.stdout)["opened"] is True


def test_restart_refuses_claude_before_stopping_anything(monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr(chat, "stop_app", lambda port: pytest.fail("stopped"))
    result = CliRunner().invoke(app, ["app", "--port", "4793", "--restart"])
    assert result.exit_code == 1
    assert "Claude can't start the app" in result.stderr
