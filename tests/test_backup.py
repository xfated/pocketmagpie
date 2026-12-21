import json
import re
import shutil
import stat
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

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
    put(chat_folder() / "abc.jsonl", '{"chat": 1}\n')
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
    chats = tree(chat_folder())
    wipe_home()
    result = run("import", zip_path)
    assert "home/songs/tune.flac" in result["added"]
    after = tree(home())
    for name in ("songs/tune.flac", "taste.json", "pictures/deep/er/logo.png"):
        assert after[name] == before[name]
    assert tree(chat_folder()) == chats
    assert not any(name.startswith(("models", "editor")) for name in after)
    imported = Config.load(config_path())
    assert imported.vibes == {"calm": {"cut": 2}}
    assert imported.freesound_key is None and imported.active_folder is None


def test_everything_adds_models(tmp_path):
    fill_home()
    assert "home/models/beats/weights.bin" in names(export(tmp_path, "--everything"))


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
    ],
    ids=[
        "dotdot",
        "absolute",
        "editor",
        "editor-in-capitals",
        "link",
        "not-in-manifest",
        "wrong-sha",
    ],
)
def test_a_bad_zip_is_refused_and_nothing_is_written(tmp_path, change):
    bad = tampered(tmp_path, change)
    wipe_home()
    error = run("import", bad, code=1)
    assert "Fix:" in error
    assert not home().exists() and not (Path.home() / ".claude").exists()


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
    assert "project/notes.json" in without["left_out"]
    assert not (folder / ".pocketmagpie/notes.json").exists()
    run("import", zip_path, "--project")
    assert (folder / ".pocketmagpie/notes.json").read_text() == "notes"
    open_folder(folder)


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
