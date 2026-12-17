import json
import signal
import socket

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
        def __init__(self, command):
            seen.apps.append(command)

        def stop(self):
            seen.events.append("stop")

    def fake_run(command, cwd, env):
        seen.events.append("claude")
        seen.claudes.append((command, cwd, env))
        seen.sigint_during_claude = signal.getsignal(signal.SIGINT)
        return 3

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat.shutil, "which", lambda name: "/bin/claude")
    monkeypatch.setattr(chat, "port_in_use", lambda port: seen.checked.append(port))
    monkeypatch.setattr(chat.tools, "Detached", FakeApp)
    monkeypatch.setattr(chat.tools, "run_attached", fake_run)
    return seen


def test_claude_is_started_in_the_kit_with_the_first_message(started, tmp_path):
    result = run_chat()
    assert result.exit_code == 3
    assert "trust" in result.stdout
    [(command, cwd, env)] = started.claudes
    assert command == [*chat.COMMAND, "--", chat.FIRST_MESSAGE]
    assert cwd == tmp_path / "home/.pocketmagpie/editor"
    assert env["PMAG_ACTOR"] == "claude"


def test_the_app_starts_on_the_port_given(started):
    run_chat("--port", "5000")
    assert started.apps == [["pmag", "app", "--port", "5000"]]
    assert started.checked == [5000]


def test_the_app_runs_in_its_own_session_as_the_user(monkeypatch):
    popen = {}

    class FakeProcess:
        def __init__(self, command, **options):
            popen.update(options, command=command)

        def terminate(self):
            popen["ended"] = ["terminate"]

        def wait(self):
            popen["ended"].append("wait")

    monkeypatch.setattr(tools.subprocess, "Popen", FakeProcess)
    monkeypatch.setenv("PMAG_ACTOR", "someone")
    tools.Detached(["pmag"]).stop()
    assert popen["command"] == ["pmag"]
    assert popen["start_new_session"] is True
    assert popen["env"]["PMAG_ACTOR"] == "someone"
    assert popen["ended"] == ["terminate", "wait"]


def test_the_app_uses_the_default_port_of_pmag_app(started):
    run_chat()
    assert started.apps[0][-1] == "4747"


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
    assert len(started.claudes) == 1
    assert "stop" not in started.events


def test_ctrl_c_is_ignored_while_claude_runs_and_restored_after(started):
    before = signal.getsignal(signal.SIGINT)
    run_chat()
    assert started.sigint_during_claude == signal.SIG_IGN
    assert signal.getsignal(signal.SIGINT) == before


def test_the_json_gives_the_full_command_and_starts_nothing(started):
    answer = json.loads(run_chat("--json").stdout)
    assert answer["command"] == [*chat.COMMAND, "--", chat.FIRST_MESSAGE]
    assert answer["first_message"] == chat.FIRST_MESSAGE
    assert started.apps == [] and started.claudes == []


def test_a_port_is_in_use_when_something_accepts_connections():
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert chat.port_in_use(port) is True
    assert chat.port_in_use(port) is False


def test_the_port_has_the_limits_of_pmag_app(started):
    assert run_chat("--port", "80").exit_code != 0
    assert run_chat("--port", "70000").exit_code != 0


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


def test_files_the_kit_did_not_install_are_kept(kit, tmp_path):
    run_chat("--json")
    installed = tmp_path / "home/.pocketmagpie/editor"
    (installed / ".claude/settings.local.json").write_text("mine")
    (kit / "CLAUDE.md").write_text("two")
    run_chat("--json")
    assert (installed / ".claude/settings.local.json").read_text() == "mine"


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
