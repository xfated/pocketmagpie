import json
import os
import pty
import sys

import pytest
from helpers import ffmpeg
from typer.testing import CliRunner

from pocketmagpie import cli, colour, state
from pocketmagpie.cli import app
from pocketmagpie.scan import File, library, original, scan
from pocketmagpie.state import UserError, open_folder

HOSTILE = "a\x1b]0;x\x07\x1b[2J.jpg"


def _read_all(terminal):
    out = b""
    while True:
        try:
            chunk = os.read(terminal, 4096)
        except OSError:
            return out
        if not chunk:
            return out
        out += chunk


@pytest.fixture
def hostile(folder, tmp_path):
    (folder.root / HOSTILE).symlink_to(tmp_path / "nowhere.jpg")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def link_to_outside(folder, tmp_path):
    outside = tmp_path / "private.jpg"
    ffmpeg("-f", "lavfi", "-i", "color=size=64x64", "-frames:v", "1", str(outside))
    (folder.root / "a.jpg").symlink_to(outside)


def test_scan_skips_a_file_link_and_says_why(folder, tmp_path):
    link_to_outside(folder, tmp_path)
    result = scan(folder)
    assert not library(folder).files
    assert result.unreadable == {"a.jpg": "link, skipped"}


def test_original_refuses_a_link_and_a_path_outside(folder, tmp_path):
    link_to_outside(folder, tmp_path)
    for path in ("a.jpg", "../private.jpg"):
        with pytest.raises(UserError, match="outside the folder|link"):
            original(folder, File(id="x", path=path, copies=[], kind="photo"))


def test_names_reach_the_terminal_with_control_characters_escaped(hostile, folder):
    result = CliRunner().invoke(app, ["open", str(folder.root)])
    result = CliRunner().invoke(app, ["scan"])
    assert "\x1b" not in result.stdout and "\x07" not in result.stdout
    assert "\\x1b]0;x\\x07\\x1b[2J" in result.stdout


def test_a_pty_gets_no_raw_escape_from_a_file_name(hostile, folder, tmp_path):
    environment = {**os.environ, "HOME": str(tmp_path / "home")}
    code = "from pocketmagpie.cli import app; app()"
    out = b""
    for args in (["open", str(folder.root)], ["scan"]):
        pid, terminal = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, "-c", code, *args], environment)
        out += _read_all(terminal)
        os.waitpid(pid, 0)
    assert b"link, skipped" in out
    assert b"\x1b]0;x" not in out and b"\x1b[2J" not in out
    assert b"\\x1b]0;x\\x07\\x1b[2J" in out


def test_filters_read_a_path_with_equals_in_a_named_option(tmp_path):
    odd = tmp_path / "Trip=2026"
    odd.mkdir()
    cube = odd / "look.cube"
    cube.write_text("LUT_3D_SIZE 2\n" + "0 0 0\n1 0 0\n0 1 0\n1 1 0\n" * 2)
    picture = odd / "a=b.png"
    ffmpeg("-f", "lavfi", "-i", "color=size=16x16", "-frames:v", "1", str(picture))
    for graph in (
        f"color=size=16x16:rate=1:duration=1,{colour.lut_filter(cube)}",
        f"{colour.movie_filter(picture)},scale=8:8",
    ):
        ffmpeg("-filter_complex", graph, "-frames:v", "1", "-f", "null", "-")


def test_docs_for_editor_is_refused_for_claude_and_changes_nothing(
    tmp_path, monkeypatch
):
    reference = tmp_path / "editor/commands.md"
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "REFERENCE", reference)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    result = CliRunner().invoke(app, ["docs", "--for-editor", "--json"])
    assert result.exit_code == 1
    assert "Fix:" in result.stderr
    assert not reference.parent.exists()
    assert json.loads(CliRunner().invoke(app, ["docs", "--json"]).stdout)["text"]


def test_an_ordinary_path_makes_the_plain_filter_string(tmp_path):
    path = tmp_path / "look.cube"
    assert colour.lut_filter(path) == f"lut3d={path}"
    assert colour.movie_filter(path) == f"movie={path}"


def test_the_activity_log_error_escapes_control_characters(folder, monkeypatch, capsys):
    def refuse(self, *args):
        raise UserError(f"no {HOSTILE}")

    monkeypatch.setattr(state.Folder, "state", property(refuse))
    CliRunner().invoke(app, ["status"])
    assert "\x1b" not in capsys.readouterr().err


def test_docs_for_editor_works_below_a_linked_parent_and_refuses_a_linked_file(
    tmp_path, monkeypatch
):
    real = tmp_path / "real"
    (real / "repo").mkdir(parents=True)
    (tmp_path / "home").symlink_to(real)
    kit = tmp_path / "home/repo/editor"
    reference = kit / "commands.md"
    monkeypatch.setattr(cli, "ROOT", tmp_path / "home/repo")
    monkeypatch.setattr(cli, "KIT", kit)
    monkeypatch.setattr(cli, "REFERENCE", reference)
    result = CliRunner().invoke(app, ["docs", "--for-editor", "--json"])
    assert result.exit_code == 0, result.stderr
    assert reference.stat().st_mode & 0o777 == 0o644
    reference.unlink()
    reference.symlink_to(tmp_path / "elsewhere.md")
    assert CliRunner().invoke(app, ["docs", "--for-editor"]).exit_code == 1
    assert not (tmp_path / "elsewhere.md").exists()
