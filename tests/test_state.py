import json
import os

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.scan import scan_step
from pocketmagpie.state import Config, Folder, Step, StepStatus, UserError, file_hash


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Trip"
    root.mkdir()
    return Folder(root)


@pytest.fixture
def pmag(tmp_path, monkeypatch):
    """Runs a command with its own home folder."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return lambda *args: CliRunner().invoke(app, [*map(str, args)])


def test_open_remembers_the_folder_and_the_recent_ones(pmag, tmp_path):
    folders = [tmp_path / f"trip{number}" for number in range(12)]
    result = pmag("active")
    assert (result.exit_code, "pmag open" in result.stderr) == (1, True)
    for path in [*folders, folders[5]]:
        path.mkdir(exist_ok=True)
        assert pmag("open", path).exit_code == 0
    assert json.loads(pmag("active", "--json").stdout) == {
        "active_folder": str(folders[5].resolve())
    }
    assert pmag("active").stdout == f"{folders[5].resolve()}\n"
    config = Config.load(tmp_path / "home/.pocketmagpie/config.json")
    newest = [folders[n].resolve() for n in (5, 11, 10, 9, 8, 7, 6, 4, 3, 2)]
    assert config.recent_folders == newest
    folders[5].rmdir()  # Like an unplugged drive.
    assert "connect the drive" in pmag("status").stderr


def test_a_linked_state_folder_is_refused(folder, tmp_path):
    folder.state.symlink_to(tmp_path)
    with pytest.raises(UserError, match="is a link"):
        Folder(folder.root)


def test_nothing_is_saved_through_a_link_in_the_state_folder(folder, tmp_path):
    folder.state.mkdir()
    (folder.state / "stamps").symlink_to(tmp_path)
    with pytest.raises(UserError, match="stamps is a link"):
        scan_step(folder).run(lambda: (None, []))
    assert not (tmp_path / "scan.json").exists()


def test_media_skips_hidden_and_our_own_files(folder):
    for name in (
        "a.MOV",
        "sub/b.jpg",
        "sub/Exports/c.mp3",
        "exports/no.mp4",
        ".pocketmagpie/no.mp4",
        "._a.MOV",
        "notes.txt",
    ):
        (folder.root / name).parent.mkdir(parents=True, exist_ok=True)
        (folder.root / name).touch()
    (folder.root / "dangling.mov").symlink_to(folder.root / "gone.mov")
    names = [str(path.relative_to(folder.root)) for path in folder.media()]
    assert names == ["a.MOV", "sub/Exports/c.mp3", "sub/b.jpg"]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ('{"active_foldr": "x"}', "active_foldr"),
        ('{"active_folder": ', "the file"),
        (None, "can't be read"),
    ],
)
def test_a_broken_file_is_named_with_the_place(tmp_path, text, problem):
    path = tmp_path / "config.json"
    if text:
        path.write_text(text)
    with pytest.raises(UserError, match=problem) as error:
        Config.load(path)
    assert str(path) in str(error.value)


def test_a_link_to_a_device_is_refused(tmp_path):
    path = tmp_path / "config.json"
    path.symlink_to("/dev/null")  # Others, such as /dev/zero, never end.
    for read in (Config.load, file_hash):
        with pytest.raises(UserError, match="not a normal file"):
            read(path)


def test_a_failed_save_keeps_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "new/config.json"
    Config().save(path)
    before = path.read_bytes()

    def fail(temporary, _):
        # A move from another drive would not be one step.
        assert os.path.dirname(temporary) == str(path.parent)
        raise OSError

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        Config(recent_folders=["x"]).save(path)
    assert path.read_bytes() == before


def test_step_status_follows_inputs_outputs_failures_and_needs(folder):
    inputs = {"song": "1", "pacing": "1"}
    step = Step("assemble", folder.state / "stamps", lambda: dict(inputs))
    made = folder.root / "cut.json"

    def status(**needs):
        needs = {name: StepStatus(status=value) for name, value in needs.items()}
        found = step.status(needs)
        return found.status, found.reason

    def work():
        made.touch()
        return None, [made]

    assert status() == ("missing", "never run")
    assert status(scan="ready", song="failed") == ("blocked", "song is failed")
    step.run(work)
    assert status(song="ready") == ("ready", "")
    inputs["pacing"] = "2"
    del inputs["song"]
    assert status() == ("stale", "changed: pacing, song")
    step.run(work)
    made.unlink()
    assert status() == ("stale", "deleted: ../cut.json")

    def stop():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        step.run(stop)
    assert status() == ("failed", "KeyboardInterrupt:")


def test_stamp_records_who_ran_the_step(folder, monkeypatch):
    step = Step("scan", folder.state / "stamps", dict)
    path = folder.state / "stamps/scan.json"
    monkeypatch.delenv("PMAG_ACTOR", raising=False)
    step.run(lambda: (None, []))
    assert json.loads(path.read_text())["actor"] == "you-terminal"
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    step.run(lambda: (None, []))
    assert json.loads(path.read_text())["actor"] == "claude"


def test_an_unreadable_folder_is_an_error_and_not_empty(folder):
    (folder.root / "sub").mkdir(mode=0o000)
    with pytest.raises(PermissionError):
        folder.media()


def test_status_says_to_scan_until_the_files_are_known(pmag, folder):
    pmag("open", folder.root)
    clip = folder.root / "a.mov"
    clip.touch()
    shown = json.loads(pmag("status", "--json").stdout)
    assert (shown["steps"]["scan"]["status"], shown["next"]) == ("missing", "pmag scan")
    assert shown["folder"] == str(folder.root)
    scan_step(folder).run(lambda: (None, []))
    assert "scan: ready" in pmag("status").stdout
    clip.write_bytes(b"longer")
    assert "scan: stale (changed: files)" in pmag("status").stdout
    scan_step(folder).run(lambda: (None, []))
    clip.rename(folder.root / "b.mov")
    assert "scan: stale (changed: files)" in pmag("status").stdout
