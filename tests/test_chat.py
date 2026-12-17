import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie import chat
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


def test_claude_is_started_in_the_kit_as_the_spec_says(kit, tmp_path, monkeypatch):
    seen = {}

    def fake_exec(file, command, env):
        seen.update(command=command, cwd=Path.cwd(), actor=env["PMAG_ACTOR"])
        raise SystemExit(3)

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(chat.shutil, "which", lambda name: "/bin/claude")
    monkeypatch.setattr(chat.os, "execvpe", fake_exec)
    result = run_chat()
    assert result.exit_code == 3
    assert "trust" in result.stdout
    assert seen == {
        "command": chat.COMMAND,
        "cwd": (tmp_path / "home/.pocketmagpie/editor").resolve(),
        "actor": "claude",
    }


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
