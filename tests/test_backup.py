import hashlib
import json
import re
import shutil
import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from pocketmagpie import backup
from pocketmagpie.chat import installed_kit
from pocketmagpie.cli import app
from pocketmagpie.state import (
    MACHINE_SETTINGS,
    PORTABLE_SETTINGS,
    Config,
    config_path,
    open_folder,
)

MANIFEST = "pocketmagpie-export.json"


@pytest.fixture(autouse=True)
def own_claude_folder(monkeypatch):
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)


def home() -> Path:
    return Path.home() / ".pocketmagpie"


def chat_folder() -> Path:
    name = re.sub(r"[^A-Za-z0-9]", "-", str(installed_kit()))
    return Path.home() / ".claude/projects" / name


def put(path: Path, content: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    return path


def fill_home() -> None:
    put(home() / "songs/tune.flac", b"sound")
    put(home() / "songs/tune.json", "{}")
    put(home() / "taste.json", '{"taste": 1}')
    put(home() / "techniques/grid.json", "{}")
    put(home() / "techniques/grid.mp4", b"\x00\x01video")
    put(home() / "pictures/deep/er/logo.png", b"png")
    put(home() / "models/beats/weights.bin", b"weights")
    put(home() / "editor/.claude/settings.json", "{}")
    put(home() / "songs.lock", "")
    put(home() / "app.log", "log")
    put(home() / "notes/CLAUDE.md", "instructions")
    put(chat_folder() / "abc.jsonl", '{"chat": 1}\n')
    put(chat_folder() / "memory/MEMORY.md", "memory")
    Config(
        active_folder=Path("/somewhere"),
        freesound_key="secret",
        vibes={"calm": {"cut": 2}},
        watcher="local",
    ).save(config_path())


def run(*args, code=0):
    result = CliRunner().invoke(app, [*map(str, args), "--json"])
    assert result.exit_code == code, result.stderr + result.stdout
    return json.loads(result.stdout) if code == 0 else result.stderr


def export(tmp_path, *flags) -> Path:
    target = tmp_path / "out.zip"
    run("export", target, *flags)
    return target


def names(path: Path) -> set[str]:
    with zipfile.ZipFile(path) as zip_file:
        return set(zip_file.namelist())


def wipe_home() -> None:
    shutil.rmtree(home())
    shutil.rmtree(Path.home() / ".claude")


def tree(root: Path) -> dict[str, bytes]:
    return {
        each.relative_to(root).as_posix(): each.read_bytes()
        for each in sorted(root.rglob("*"))
        if each.is_file()
    }


def test_round_trip_into_a_fresh_home(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    found = names(zip_path)
    assert {
        "home/songs/tune.flac",
        "home/songs/tune.json",
        "home/taste.json",
        "home/techniques/grid.json",
        "home/techniques/grid.mp4",
        "home/pictures/deep/er/logo.png",
        "home/config.json",
        "chat/abc.jsonl",
        MANIFEST,
    } == found
    with zipfile.ZipFile(zip_path) as zip_file:
        saved = json.loads(zip_file.read("home/config.json"))
    assert set(saved) == {"vibes"}

    before = tree(home())
    wipe_home()
    result = run("import", zip_path)
    assert "home/songs/tune.flac" in result["added"]
    after = tree(home())
    for name in ("songs/tune.flac", "taste.json", "pictures/deep/er/logo.png"):
        assert after[name] == before[name]
    assert tree(chat_folder()) == {"abc.jsonl": b'{"chat": 1}\n'}
    imported = Config.load(config_path())
    assert imported.vibes == {"calm": {"cut": 2}}
    assert imported.freesound_key is None and imported.active_folder is None


def test_everything_adds_the_projects_small_copies(tmp_path):
    make_project(tmp_path)
    found = names(export(tmp_path, "--project", "--everything"))
    assert "project/proxies/c1.mp4" in found


def test_a_differing_file_is_kept_and_replace_backs_it_up(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    put(home() / "taste.json", "mine")
    kept = run("import", zip_path)
    assert kept["differs"] == ["home/taste.json"] and kept["replaced"] == []
    assert (home() / "taste.json").read_text() == "mine"

    replaced = run("import", zip_path, "--replace")
    assert replaced["replaced"] == ["home/taste.json"]
    assert (home() / "taste.json").read_text() == '{"taste": 1}'
    backup = Path(replaced["backup"].replace("~", str(Path.home()), 1))
    assert (backup / "home/taste.json").read_text() == "mine"


def test_replacing_config_keeps_this_macs_settings(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    Config(active_folder=Path("/mine"), freesound_key="mine", vibes={"wild": {}}).save(
        config_path()
    )
    run("import", zip_path, "--replace")
    config = Config.load(config_path())
    assert config.vibes == {"calm": {"cut": 2}}
    assert config.active_folder == Path("/mine") and config.freesound_key == "mine"


def tampered(tmp_path, change) -> Path:
    fill_home()
    source = export(tmp_path)
    target = tmp_path / "bad.zip"
    with zipfile.ZipFile(source) as read, zipfile.ZipFile(target, "w") as write:
        manifest = json.loads(read.read(MANIFEST))
        members = {
            name: read.read(name) for name in read.namelist() if name != MANIFEST
        }
        change(manifest, members, write)
        for name, content in members.items():
            write.writestr(name, content)
        write.writestr(MANIFEST, json.dumps(manifest))
    return target


def rename(old, new):
    def change(manifest, members, _write):
        members[new] = members.pop(old)
        manifest["files"][new] = manifest["files"].pop(old)

    return change


def add_link(manifest, members, write):
    info = zipfile.ZipInfo("home/songs/link")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    write.writestr(info, "/etc/passwd")
    manifest["files"]["home/songs/link"] = {"bytes": 11, "sha256": "0" * 64}


def add_member(name, content=b"x"):
    def change(manifest, members, _write):
        members[name] = content
        manifest["files"][name] = {
            "bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }

    return change


def config_in_capitals(manifest, members, _write):
    members["home/Config.json"] = members.pop("home/config.json")
    manifest["files"]["home/Config.json"] = manifest["files"].pop("home/config.json")


def not_in_manifest(manifest, members, _write):
    members["home/extra.txt"] = b"x"


def wrong_sha(manifest, members, _write):
    manifest["files"]["home/taste.json"]["sha256"] = "0" * 64


@pytest.mark.parametrize(
    "change",
    [
        rename("home/taste.json", "home/../x"),
        rename("home/taste.json", "/abs"),
        rename("home/taste.json", "home/editor/.claude/settings.json"),
        rename("home/taste.json", "home/Editor/.claude/settings.json"),
        add_link,
        not_in_manifest,
        wrong_sha,
        config_in_capitals,
        add_member("home/taste.json/y"),
        rename("home/taste.json", "home/CLAUDE.md"),
        add_member("home/.claude/settings.json"),
        add_member("chat/memory/MEMORY.md"),
        rename("home/taste.json", "home/models/beats/weights.bin"),
        rename("home/taste.json", "chat/work-1.jsonl"),
        rename("home/taste.json", "home/pictures/.pocketmagpie/x"),
    ],
    ids=[
        "dotdot",
        "absolute",
        "editor",
        "editor-in-capitals",
        "link",
        "not-in-manifest",
        "wrong-sha",
        "config-in-capitals",
        "member-inside-a-member",
        "instructions",
        "claude-settings",
        "chat-memory",
        "models",
        "scratch-in-chat",
        "state-folder-name",
    ],
)
def test_a_bad_zip_is_refused_and_nothing_is_written(tmp_path, change):
    bad = tampered(tmp_path, change)
    wipe_home()
    error = run("import", bad, code=1)
    assert "Fix:" in error
    assert not home().exists() and not (Path.home() / ".claude").exists()


@pytest.mark.parametrize("on_disk", ["link", "file"])
def test_a_link_or_file_in_the_middle_of_a_path_is_refused_before_writing(
    tmp_path, on_disk
):
    bad = tampered(tmp_path, rename("home/taste.json", "home/sounds/a.json"))
    wipe_home()
    outside = tmp_path / "outside"
    outside.mkdir()
    home().mkdir(parents=True)
    if on_disk == "link":
        (home() / "sounds").symlink_to(outside)
    else:
        put(home() / "sounds", "a file")
    assert "Fix:" in run("import", bad, code=1)
    assert not list(outside.iterdir()) and not (home() / "config.json").exists()


def test_a_state_folder_name_cannot_lead_out_through_a_link(tmp_path):
    bad = tampered(tmp_path, rename("home/taste.json", "home/sounds/.pocketmagpie/x"))
    wipe_home()
    outside = tmp_path / "outside"
    outside.mkdir()
    home().mkdir(parents=True)
    (home() / "sounds").symlink_to(outside)
    assert "Fix:" in run("import", bad, code=1)
    assert not list(outside.iterdir())


def test_a_failed_write_names_the_files_already_written(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    wipe_home()
    real = backup.write_atomically
    calls = []

    def failing(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 3:
            raise OSError(28, "No space left on device")
        real(*args, **kwargs)

    monkeypatch.setattr(backup, "write_atomically", failing)
    error = run("import", zip_path, code=1)
    assert "Fix:" in error and str(calls[0].name) in error


def test_the_backup_copies_count_towards_the_free_space(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    put(home() / "taste.json", "mine")
    new = len('{"taste": 1}')
    monkeypatch.setattr(
        backup.shutil, "disk_usage", lambda _path: SimpleNamespace(free=new + 3)
    )
    assert "free" in run("import", zip_path, "--replace", code=1)
    assert (home() / "taste.json").read_text() == "mine"


def test_project_files_of_another_folder_are_refused(tmp_path):
    make_project(tmp_path)
    zip_path = export(tmp_path, "--project")
    other = tmp_path / "Other"
    other.mkdir()
    open_folder(other)
    error = run("import", zip_path, "--project", code=1)
    assert "trip" in error and "pmag open" in error


def make_project(tmp_path) -> Path:
    folder = tmp_path / "Trip"
    put(folder / ".pocketmagpie/notes.json", "notes")
    put(folder / ".pocketmagpie/proxies/c1.mp4", b"small")
    put(folder / ".pocketmagpie/stamps/a.json", "{}")
    config_path().parent.mkdir(parents=True, exist_ok=True)
    Config(active_folder=folder).save(config_path())
    return folder


def test_project_round_trip_leaves_proxies_out(tmp_path):
    folder = make_project(tmp_path)
    zip_path = export(tmp_path, "--project")
    assert {"project/notes.json", "project/stamps/a.json"} <= names(zip_path)
    assert not any("proxies" in name for name in names(zip_path))
    assert json.loads(zipfile.ZipFile(zip_path).read(MANIFEST))["project"] == "trip"

    (folder / ".pocketmagpie/notes.json").unlink()
    without = run("import", zip_path)
    assert "project/notes.json" in without["project_files_left_out"]
    assert not (folder / ".pocketmagpie/notes.json").exists()
    run("import", zip_path, "--project")
    assert (folder / ".pocketmagpie/notes.json").read_text() == "notes"


def test_dry_run_writes_nothing(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    wipe_home()
    result = run("import", zip_path, "--dry-run")
    assert "home/taste.json" in result["added"]
    assert not home().exists() and not (Path.home() / ".claude").exists()


def test_claude_cannot_import_or_name_the_zip(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert "Only a person" in run("import", zip_path, code=1)
    error = run("export", tmp_path / "y.zip", code=1)
    assert "Fix:" in error and not (tmp_path / "y.zip").exists()
    assert run("export")["zip"].startswith("~/Downloads/pocketmagpie-")


def test_export_refuses_an_existing_zip(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    assert "exists" in run("export", zip_path, code=1)


def test_every_setting_is_portable_or_machine():
    fields = set(Config.model_fields)
    assert fields == set(PORTABLE_SETTINGS) | set(MACHINE_SETTINGS)
    assert not set(PORTABLE_SETTINGS) & set(MACHINE_SETTINGS)
