import hashlib
import json
import re
import shutil
import stat
import struct
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from pocketmagpie import backup, eyes, sam, say, text_engine
from pocketmagpie.chat import installed_kit
from pocketmagpie.cli import app
from pocketmagpie.localmodel import packages_python
from pocketmagpie.state import (
    MACHINE_SETTINGS,
    PORTABLE_SETTINGS,
    Appeared,
    Config,
    UserError,
    config_path,
    is_locked,
    open_folder,
    write_new,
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
    put(home() / "reference-parts/flip.json", "{}")
    put(home() / "reference-parts/flip.jpg", b"sheet")
    put(home() / "pictures/deep/er/logo.png", b"png")
    put(home() / "models/beats/weights.bin", b"weights")
    put(home() / "fonts/0.ttf", b"font")
    put(home() / "engines/watch_mlx/bin/python", b"program")
    put(home() / "samples/blur-0a1b2c3d4e5f.mp4", b"sample")
    put(home() / "effect-examples/flash.mp4", b"example")
    put(home() / "editor/.claude/settings.json", "{}")
    put(home() / "songs.lock", "")
    put(home() / "app.log", "log")
    put(home() / "shell.log", "trace")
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
        "home/reference-parts/flip.json",
        "home/reference-parts/flip.jpg",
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


def not_in_manifest(manifest, members, _write):
    members["home/extra.txt"] = b"x"


def wrong_sha(manifest, members, _write):
    manifest["files"]["home/taste.json"]["sha256"] = "0" * 64


def project_files_without_a_project(manifest, members, write):
    add_member("project/notes.json")(manifest, members, write)
    manifest["project"] = None


@pytest.mark.parametrize(
    "change",
    [
        rename("home/taste.json", "home/../x"),
        rename("home/taste.json", "home/editor/.claude/settings.json"),
        rename("home/taste.json", "home/Editor/.claude/settings.json"),
        add_link,
        not_in_manifest,
        wrong_sha,
        rename("home/config.json", "home/Config.json"),
        add_member("home/taste.json/y"),
        rename("home/taste.json", "home/CLAUDE.md"),
        rename("home/taste.json", "home"),
        add_member("project/activity.jsonl"),
        add_member("project/approvals.jsonl"),
        project_files_without_a_project,
        add_member("chat/memory/MEMORY.md"),
        rename("home/taste.json", "chat/work-1.jsonl"),
        rename("home/taste.json", "home/pictures/.pocketmagpie/x"),
    ],
    ids=[
        "dotdot",
        "editor",
        "editor-in-capitals",
        "link",
        "not-in-manifest",
        "wrong-sha",
        "config-in-capitals",
        "member-inside-a-member",
        "instructions",
        "bare-home",
        "activity-log",
        "approvals",
        "project-files-without-a-project",
        "chat-memory",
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
    real = backup.write_new
    calls = []

    def failing(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 3:
            raise OSError(28, "No space left on device")
        real(*args, **kwargs)

    monkeypatch.setattr(backup, "write_new", failing)
    error = run("import", zip_path, code=1)
    assert "Fix:" in error and str(calls[0].name) in error
    assert "No space left on device" in error and "free some space" not in error


def test_a_failed_write_after_a_replacement_names_the_backup(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    put(home() / "taste.json", "mine")
    real = backup.write_atomically
    calls = []

    def failing(*args, **kwargs):
        calls.append(args[0])
        if len(calls) == 1:
            raise OSError(5, "Input/output error")
        real(*args, **kwargs)

    monkeypatch.setattr(backup, "write_atomically", failing)
    error = run("import", zip_path, "--replace", code=1)
    assert "import-" in error and "Input/output error" in error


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


def test_an_older_export_without_project_files_is_imported_with_its_project(tmp_path):
    folder = tmp_path / "Trip"
    folder.mkdir()
    open_folder(folder)

    def older(manifest, _members, _write):
        manifest["format"] = backup.FORMAT_BEFORE_WORKFLOWS
        manifest["project"] = "trip"

    zip_path = tampered(tmp_path, older)
    wipe_home()
    open_folder(folder)
    run("import", zip_path, "--project")
    assert (home() / "taste.json").is_file()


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
    put(folder / ".pocketmagpie/analysis/proxies/c1.mp4", b"small")
    put(folder / ".pocketmagpie/stamps/a.json", "{}")
    put(folder / ".pocketmagpie/activity.jsonl", "{}\n")
    put(folder / ".pocketmagpie/approvals.jsonl", "{}\n")
    config_path().parent.mkdir(parents=True, exist_ok=True)
    Config(active_folder=folder).save(config_path())
    return folder


@pytest.mark.parametrize(
    ("flags", "has_proxies"),
    [(("--project",), False), (("--project", "--everything"), True)],
    ids=["small-copies-out", "everything"],
)
def test_project_round_trip_and_the_small_copies(tmp_path, flags, has_proxies):
    folder = make_project(tmp_path)
    zip_path = export(tmp_path, *flags)
    found = names(zip_path)
    assert {"project/notes.json", "project/stamps/a.json"} <= found
    assert ("project/analysis/proxies/c1.mp4" in found) == has_proxies
    assert "project/activity.jsonl" not in found
    assert "project/approvals.jsonl" not in found
    assert json.loads(zipfile.ZipFile(zip_path).read(MANIFEST))["project"] == "trip"

    (folder / ".pocketmagpie/notes.json").unlink()
    without = run("import", zip_path)
    assert "project/notes.json" in without["project_files_left_out"]
    assert not (folder / ".pocketmagpie/notes.json").exists()
    run("import", zip_path, "--project")
    assert (folder / ".pocketmagpie/notes.json").read_text() == "notes"


def test_everything_without_a_project_is_refused(tmp_path):
    fill_home()
    error = run("export", tmp_path / "x.zip", "--everything", code=1)
    assert "--project" in error and "Fix:" in error


def test_the_homes_files_are_locked_while_they_are_judged(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    seen = []
    real = backup.status_of

    def watching(*args):
        seen.append(is_locked(home() / "taste.lock"))
        return real(*args)

    monkeypatch.setattr(backup, "status_of", watching)
    run("import", zip_path)
    assert seen and all(seen)


def test_the_projects_locks_are_held_while_it_is_judged(tmp_path, monkeypatch):
    folder = make_project(tmp_path)
    put(folder / ".pocketmagpie/stamps/notes.lock", "")
    zip_path = export(tmp_path, "--project")
    seen = []
    real = backup.status_of

    def watching(*args):
        seen.append(is_locked(folder / ".pocketmagpie/stamps/notes.lock"))
        return real(*args)

    monkeypatch.setattr(backup, "status_of", watching)
    run("import", zip_path, "--project")
    assert seen and all(seen)


def test_imported_files_are_private(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    wipe_home()
    run("import", zip_path)
    assert stat.S_IMODE((home() / "taste.json").stat().st_mode) & 0o077 == 0


def test_a_damaged_zip_is_refused_and_nothing_is_written(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    data = bytearray(zip_path.read_bytes())
    with zipfile.ZipFile(zip_path) as archive:
        info = archive.getinfo("home/taste.json")
    name_size, extra_size = struct.unpack_from("<HH", data, info.header_offset + 26)
    start = info.header_offset + 30 + name_size + extra_size
    for at in range(start, start + info.compress_size):
        data[at] ^= 0xFF
    zip_path.write_bytes(data)
    wipe_home()
    error = run("import", zip_path, code=1)
    assert "damaged" in error and not home().exists()


def test_a_home_that_is_a_link_is_followed(tmp_path):
    fill_home()
    zip_path = export(tmp_path)
    wipe_home()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    home().symlink_to(elsewhere)
    run("import", zip_path)
    assert (elsewhere / "taste.json").read_text() == '{"taste": 1}'


def test_a_running_chat_stops_an_import_of_chats(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    wipe_home()
    monkeypatch.setattr(backup, "running_chat", lambda: object())
    error = run("import", zip_path, code=1)
    assert "quit the chat" in error
    assert not (home() / "taste.json").exists()
    assert not (Path.home() / ".claude").exists()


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


@pytest.mark.parametrize(
    "program",
    [
        text_engine.fetched_launcher,
        text_engine.compiled_code_folder,
        lambda: packages_python(eyes.ENGINE),
        lambda: packages_python(sam.ENGINE),
        lambda: packages_python(say.ENGINE),
    ],
    ids=["text", "compiled-text", "watch", "cutouts", "voice"],
)
def test_a_program_that_pmag_runs_never_comes_from_a_zip(program):
    name = f"home/{program().relative_to(home()).as_posix()}"
    with pytest.raises(UserError, match="never writes"):
        backup.refuse_unsafe_name(name)


def test_every_setting_is_portable_or_machine():
    fields = set(Config.model_fields)
    assert fields == set(PORTABLE_SETTINGS) | set(MACHINE_SETTINGS)
    assert not set(PORTABLE_SETTINGS) & set(MACHINE_SETTINGS)


@pytest.mark.parametrize("typed", ["~/kept.zip", "~draft.zip"])
def test_a_zip_typed_with_a_tilde_is_written_and_read(tmp_path, monkeypatch, typed):
    fill_home()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    run("export", typed)

    written = Path.home() if typed.startswith("~/") else elsewhere
    assert (written / Path(typed).name).is_file()
    assert run("import", typed)["same"]


def test_export_never_writes_through_a_link_at_the_target(tmp_path):
    fill_home()
    victim = tmp_path / "victim.txt"
    target = tmp_path / "out.zip"
    target.symlink_to(victim)
    run("export", target, code=1)
    assert not victim.exists()


def test_export_never_writes_into_a_folder_that_is_a_link(tmp_path):
    fill_home()
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "linked").symlink_to(real)
    assert "link" in run("export", tmp_path / "linked/out.zip", code=1)
    assert not list(real.iterdir())


def test_export_keeps_a_zip_that_appears_while_it_is_written(tmp_path, monkeypatch):
    fill_home()
    target = tmp_path / "out.zip"
    real = backup.write_new

    def other_writer(path, write, *args):
        target.write_bytes(b"theirs")
        real(path, write, *args)

    monkeypatch.setattr(backup, "write_new", other_writer)
    assert "exists" in run("export", target, code=1)
    assert target.read_bytes() == b"theirs"


def test_the_exported_zip_is_private(tmp_path):
    fill_home()
    target = export(tmp_path)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_a_failed_write_leaves_no_file_behind(tmp_path):
    target = tmp_path / "deep/new.bin"

    def fail(file):
        file.write(b"half")
        raise OSError(28, "No space left on device")

    with pytest.raises(OSError):
        write_new(target, fail)
    assert not target.exists()
    assert not list(tmp_path.rglob(".partial-*"))


def test_a_failed_write_keeps_a_file_that_replaced_it(tmp_path):
    target = tmp_path / "new.bin"

    def swap_then_fail(file):
        target.unlink()
        target.write_bytes(b"theirs")
        raise OSError(5, "Input/output error")

    with pytest.raises(OSError):
        write_new(target, swap_then_fail)
    assert target.read_bytes() == b"theirs"


def test_write_new_never_writes_through_a_link(tmp_path):
    victim = tmp_path / "victim"
    target = tmp_path / "new.bin"
    target.symlink_to(victim)
    with pytest.raises(Appeared):
        write_new(target, lambda file: file.write(b"x"))
    assert not victim.exists()


def test_import_keeps_a_file_that_appears_after_planning(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    wipe_home()
    real = backup.refuse_full_disks

    def other_writer(needs):
        real(needs)
        put(home() / "taste.json", "theirs")

    monkeypatch.setattr(backup, "refuse_full_disks", other_writer)
    error = run("import", zip_path, code=1)
    assert "taste.json" in error and "kept" in error and "stopped" in error
    assert (home() / "taste.json").read_text() == "theirs"
    assert not list(home().glob(".partial-*"))


def test_replace_keeps_a_file_that_changed_after_planning(tmp_path, monkeypatch):
    fill_home()
    zip_path = export(tmp_path)
    put(home() / "taste.json", "mine")
    real = backup.refuse_full_disks

    def other_writer(needs):
        real(needs)
        put(home() / "taste.json", "changed meanwhile")

    monkeypatch.setattr(backup, "refuse_full_disks", other_writer)
    error = run("import", zip_path, "--replace", code=1)
    assert "taste.json" in error and "kept" in error
    assert (home() / "taste.json").read_text() == "changed meanwhile"
