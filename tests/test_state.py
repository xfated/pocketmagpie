import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime
from pathlib import Path

import click
import pytest
import typer

from pocketmagpie import cli, pipeline, state
from pocketmagpie.assemble import assemble_step
from pocketmagpie.project import change_settings
from pocketmagpie.scan import File, Library, scan_step
from pocketmagpie.song import song_step
from pocketmagpie.state import (
    Busy,
    Config,
    Folder,
    Step,
    StepStatus,
    UserError,
    activities,
    file_hash,
    file_sha256,
    for_page,
    locked,
    note_change,
    recorded,
)


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Trip"
    root.mkdir()
    return Folder(root)


def test_open_remembers_the_folder_and_the_recent_ones(pmag, tmp_path):
    folders = [tmp_path / f"trip{number}" for number in range(12)]
    result = pmag("active")
    assert (result.exit_code, "pmag open" in result.stderr) == (1, True)
    for path in [*folders, folders[5]]:
        path.mkdir(exist_ok=True)
        assert pmag("open", path).exit_code == 0
    assert json.loads(pmag("active", "--json").stdout)["active_folder"] == str(
        folders[5].resolve()
    )
    assert pmag("active").stdout.startswith(f"Folder: {folders[5].resolve()}\n")
    config = Config.load(tmp_path / "home/.pocketmagpie/config.json")
    newest = [folders[n].resolve() for n in (5, 11, 10, 9, 8, 7, 6, 4, 3, 2)]
    assert config.recent_folders == newest
    folders[5].rename(tmp_path / "away")
    assert "connect the drive" in pmag("status").stderr


def test_open_says_what_it_did_and_what_to_run_next(pmag, folder):
    first = pmag("open", folder.root).stdout.splitlines()
    assert first[0] == f"Now working on {folder.root}."
    assert first[1] == "Not scanned yet."
    assert first[2:] == [
        "Next: pmag scan",
        (
            "To watch and choose: pmag app. To edit with Claude: pmag chat. "
            "To see every step: pmag status."
        ),
    ]
    Library(
        files=[
            File(id="a", path="a.mp4", copies=[], kind="video"),
            File(id="e", path="e.mp4", copies=[], kind="video"),
            File(id="b", path="b.mp4", copies=[], kind="video", missing=True),
            File(id="c", path="c.jpg", copies=[], kind="photo"),
        ]
    ).save(folder.analysis / "library.json")
    again = pmag("open", folder.root).stdout
    assert f"Already working on {folder.root}." in again
    assert "The last scan found 2 video files." in again


def test_open_json_gives_the_same_facts(pmag, folder):
    first = json.loads(pmag("open", folder.root, "--json").stdout)
    assert first == {
        "active_folder": str(folder.root.resolve()),
        "already_active": False,
        "videos": None,
        "next": "pmag scan",
        "then": ["pmag app", "pmag chat"],
    }
    assert json.loads(pmag("open", folder.root, "--json").stdout)["already_active"]


def test_open_still_opens_a_folder_whose_status_is_broken(pmag, folder):
    stamps = folder.analysis / "stamps"
    stamps.mkdir(parents=True)
    (stamps / "scan.json").write_text("{bad")
    result = pmag("open", folder.root)
    assert result.exit_code == 0
    assert "Next:" not in result.stdout
    assert "next" not in json.loads(pmag("open", folder.root, "--json").stdout)


def test_active_shows_every_setting_in_use(pmag, folder, tmp_path):
    pmag("open", folder.root)
    plain = pmag("active").stdout
    assert plain.splitlines()[0] == f"Folder: {folder.root}"
    assert "Saved vibes: none" in plain
    assert "Captions language: auto (default)" in plain
    assert "Captions transcriber: whisper_cli (default)" in plain
    assert "Whisper model: default" in plain
    config = state.config()
    config.vibes = {"calm_day": {"length": 20}}
    config.captions_language = "fr"
    config.whisper_model = tmp_path / "model.bin"
    config.save(state.config_path())
    plain = pmag("active").stdout
    assert "Recent folders: " + str(folder.root) in plain
    assert "Saved vibes: calm_day" in plain
    assert "Captions language: fr\n" in plain
    assert f"Whisper model: {tmp_path}/model.bin" in plain
    assert json.loads(pmag("active", "--json").stdout) == {
        "active_folder": str(folder.root),
        "recent_folders": [str(folder.root)],
        "saved_vibes": ["calm_day"],
        "captions_language": "fr",
        "captions_transcriber": "whisper_cli",
        "whisper_model": str(tmp_path / "model.bin"),
    }


def test_a_plain_command_names_its_folder_once_and_json_does_not(
    pmag, folder, active, monkeypatch
):
    plain = pmag("set", "length=20").stdout
    assert plain.splitlines()[0] == f"Folder: {folder.root}"
    assert plain.count("Folder:") == 1
    assert (
        pmag("edit", "pace", "low", "1 bar", "--dry-run").stdout.count("Folder:") == 1
    )
    assert "Folder:" not in pmag("set", "--json").stdout
    monkeypatch.setattr(cli.edit, "show", lambda folder: {"clips": []})
    assert json.loads(pmag("build").stdout) == {"clips": []}


def test_a_linked_state_folder_is_refused(folder, tmp_path):
    folder.state.symlink_to(tmp_path)
    with pytest.raises(UserError, match="is a link"):
        Folder(folder.root)


def test_nothing_is_saved_through_a_link_in_the_state_folder(folder, tmp_path):
    folder.analysis.mkdir(parents=True)
    (folder.analysis / "stamps").symlink_to(tmp_path)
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
    names = [str(path.relative_to(folder.root)) for path in folder.media_and_links()[0]]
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
    step = Step("scan", folder.analysis / "stamps", dict)
    path = folder.analysis / "stamps/scan.json"
    monkeypatch.delenv("PMAG_ACTOR", raising=False)
    step.run(lambda: (None, []))
    assert json.loads(path.read_text())["actor"] == "you-terminal"
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    step.run(lambda: (None, []))
    assert json.loads(path.read_text())["actor"] == "claude"


def test_an_unreadable_folder_is_an_error_and_not_empty(folder):
    (folder.root / "sub").mkdir(mode=0o000)
    with pytest.raises(PermissionError):
        folder.media_and_links()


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


@pytest.fixture
def active(pmag, folder):
    pmag("open", folder.root)


def test_every_command_is_logged(pmag, folder, active, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("set", "length=20")
    assert pmag("set", "length=0").exit_code == 1
    pmag("status", "--help")
    with (folder.state / "activity.jsonl").open("a") as file:
        file.write("half a li")
    monkeypatch.setenv("PMAG_ACTOR", "Claude")
    assert "PMAG_ACTOR is 'Claude'" in pmag("status").stderr
    monkeypatch.delenv("PMAG_ACTOR")
    assert pmag("set", "--", "--help").exit_code == 1
    assert pmag("set", "\udcff").exit_code == 1
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "status", lambda folder: os.stat("/dev/null/x"))
        assert pmag("status").exit_code == 1
    opened, setting, failed, _, odd, broken = activities(folder)
    assert odd.command == r"set '\udcff'"
    assert broken.result.startswith("failed: [Errno 20] Not a directory")
    assert (opened.actor, opened.command) == ("you-terminal", f"open {folder.root}")
    assert (setting.actor, setting.result) == ("claude", "ok")
    assert setting.command == "set length=20"
    assert next(iter(setting.changed)) == "workflows/first/artifacts/project.json"
    assert failed.changed == {}
    assert failed.result.startswith("The setting length is wrong")


@pytest.mark.parametrize("link", [os.symlink, os.link])
def test_the_log_is_never_written_through_a_link(pmag, folder, active, link, tmp_path):
    other = tmp_path / "original"
    other.write_text("safe")
    (folder.state / "activity.jsonl").unlink()
    link(other, folder.state / "activity.jsonl")
    result = pmag("status")
    assert (result.exit_code, "log can't be written" in result.stderr) == (0, True)
    assert other.read_text() == "safe"


def test_why_names_the_command_that_changed_something(pmag, folder, active):
    place = folder.analysis
    place.mkdir(parents=True)
    with recorded("too early"):
        (place / "shots.json").write_text("{}")
        note_change(place / "shots.json")
        assemble_step(folder).run(lambda: (None, []))

        def work():
            change_settings(folder, {"pacing": {"low": "1 bar"}})
            return None, []

        song_step(folder).run(work)
    with pytest.MonkeyPatch.context() as patch, recorded("other"):
        change_settings(folder, {"song": {"downbeat_offset": 2}})
        patch.setenv("PMAG_ACTOR", "claude")
        with recorded("set song.start=5"):
            change_settings(folder, {"song": {"start": 5}})
    (place / "shots.json").write_text("{ }")
    answer = json.loads(pmag("why", "assemble", "--json").stdout)
    assert (answer["actor"], answer["status"]) == ("you-terminal", "blocked")
    causes = {cause["input"]: cause["command"] for cause in answer["causes"]}
    last = "set song.start=5"
    assert causes == {
        "settings.pacing": "too early",
        "settings.song": last,
        "shots.json": None,
    }
    shown = pmag("why", "assemble").stdout
    assert "shots.json changed, but the log doesn't show how" in shown
    assert f"by claude: pmag {last}" in shown
    assert "It last ran at 20" in shown
    shown = pmag("why", "song").stdout
    assert "song.downbeat_offset changed at" in shown
    named, _, body = pmag("why", "draft").stdout.partition("\n")
    assert named == f"Folder: {folder.root}"
    assert body.count("\n") == 1
    assert "Choose from: scan, proxies" in pmag("why", "sing").stderr
    with recorded("scan"):
        library = folder.analysis / "library.json"
        scan_step(folder).run(lambda: (note_change(library), []))
    (folder.root / "new.mp4").write_text("")
    assert "doesn't show how" in pmag("why", "scan").stdout


def test_why_blames_a_command_for_clips_only_if_it_changed_the_library(
    pmag, folder, active
):
    since = datetime.now().astimezone()
    own = "workflows/first/artifacts"

    def cause(name):
        return pipeline._cause(activities(folder), name, since, own).command

    pmag("set", "length=5")
    assert (cause("c001"), cause("clips")) == (None, None)
    with recorded("scan"):
        note_change(folder.analysis / "library.json")
    assert (cause("c001"), cause("clips")) == ("scan", "scan")


def test_only_one_command_at_a_time_changes_something(
    pmag, folder, active, monkeypatch
):
    monkeypatch.setattr(state, "PATIENCE", 0)
    edit = folder.artifacts / "stamps/edit.lock"
    with ThreadPoolExecutor(1) as other:
        holding = locked(edit)
        other.submit(holding.__enter__).result()
        result = pmag("set", "length=5")
        assert (result.exit_code, "still working" in result.stderr) == (3, True)
        other.submit(holding.__exit__, None, None, None).result()
    with locked(edit), locked(edit):
        pass
    assert pmag("set", "length=5").exit_code == 0


def test_a_busy_command_and_another_folder_while_a_command_runs(
    pmag, folder, active, tmp_path, monkeypatch
):
    def busy(folder):
        (tmp_path / "other").mkdir()
        new = Config(active_folder=tmp_path / "other")
        new.save(tmp_path / "home/.pocketmagpie/config.json")
        raise Busy("busy")

    monkeypatch.setattr(cli, "make_proxies", busy)
    assert pmag("proxies").exit_code == 3
    assert activities(folder)[-1].command == "proxies"


def test_a_long_reason_is_cut(folder):
    values = dict.fromkeys("abcdefg", "1")
    step = Step("cut", folder.state / "stamps", lambda: dict(values))
    step.run(lambda: (None, [folder.root / name for name in values]))
    assert step.status(needs={}).reason.endswith("e and 2 more")
    values.update(dict.fromkeys(values, "2"))
    assert step.status(needs={}).reason == "changed: a, b, c, d, e and 2 more"
    assert state.one_line(UserError("bad")) == "UserError: bad"
    assert len(state.one_line(UserError("x" * 9000))) < 400


def test_json_is_cut_to_a_short_length(capsys):
    cli._print_json({"made": 2, "warnings": ["x" * 99] * 300, "few": {"a": 1}})
    text = capsys.readouterr().out
    assert len(text) <= cli.LIMIT + 1
    shown = json.loads(text)
    assert len(shown["warnings"]) + shown["left_out"].pop("warnings") == 300
    assert (shown["made"], shown["few"], shown["left_out"]) == (2, {"a": 1}, {})
    cli._print_json({"clips": {str(n): {"song": "x" * 50} for n in range(400)}})
    shown = json.loads(capsys.readouterr().out)
    assert shown["clips"]["0"] == {"song": "x" * 50}
    cli._print_json({"bands": "low " * 3000})
    assert len(capsys.readouterr().out) < cli.LIMIT


@pytest.mark.parametrize(
    "command",
    [
        "scan",
        "proxies",
        "analyse",
        "song tune.mp3",
        "assemble",
        "render --final",
        "make-reel --length 5",
    ],
)
def test_a_dry_run_changes_nothing(pmag, folder, active, command):
    (folder.root / "a.mov").write_bytes(b"not a video")
    (folder.artifacts).mkdir(parents=True)
    (folder.artifacts / "notes.md").write_text("mine")

    def saved():
        files = [path for path in folder.root.rglob("*") if path.is_file()]
        return {p: p.read_bytes() for p in files if p.name != "activity.jsonl"}

    before = {p: v for p, v in saved().items() if p.suffix != ".lock"}
    result = pmag(*command.split(), "--dry-run")
    assert (result.exit_code, result.stderr) == (0, "")
    assert {p: v for p, v in saved().items() if p.suffix != ".lock"} == before
    if command == "scan":
        shown = "It would run:\n  scan: missing (never run)"
        assert shown in result.stdout


def test_a_failed_write_leaves_no_temporary_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"

    def fail(*_):
        raise OSError

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        Config().save(path)
    assert list(tmp_path.iterdir()) == []


def test_the_data_is_flushed_to_disk_before_the_rename(tmp_path, monkeypatch):
    calls = []

    def record(name):
        real = getattr(os, name)

        def wrapper(*args):
            calls.append(name)
            return real(*args)

        monkeypatch.setattr(os, name, wrapper)

    record("fsync")
    record("replace")
    Config().save(tmp_path / "config.json")
    assert calls == ["fsync", "replace"]


def test_a_huge_state_file_is_refused_unread(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "MAX_STATE_FILE_BYTES", 10)
    path = tmp_path / "config.json"
    path.write_text(" " * 11 + "{}")
    with pytest.raises(UserError, match="too big") as error:
        Config.load(path)
    assert str(path) in str(error.value)


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (typer.Exit(0), "ok"),
        (SystemExit(143), "stopped"),
        (KeyboardInterrupt(), "stopped"),
        (SystemExit(2), "failed with code 2"),
        (UserError("No folder is open."), "No folder is open."),
        (ValueError("x"), "failed: x"),
        (ValueError(), "failed"),
        (click.Abort(), "stopped"),
    ],
)
def test_a_command_result_says_in_words_how_it_ended(folder, active, error, result):
    with suppress(BaseException), recorded("scan"):
        raise error
    assert activities(folder)[-1].result == result


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Exit:", "ok"),
        ("Exit: ", "ok"),
        ("Exit: -1", "failed with code -1"),
        ("KeyboardInterrupt:", "stopped"),
        ("Abort: ", "stopped"),
        ("TimeoutExpired: Command timed out", "failed: Command timed out"),
        ("OSError: boom", "failed: boom"),
        ("ConnectionException: down", "failed: down"),
        ("Exit: 0", "ok"),
        ("Exit: 1", "failed with code 1"),
        ("KeyboardInterrupt: ", "stopped"),
        ("SystemExit: 143", "stopped"),
        ("SystemExit: 2", "failed with code 2"),
        ("UserError: No folder is open.", "No folder is open."),
        ("Busy: Another command runs", "Another command runs"),
        ("ValueError: x", "failed: x"),
        ("failed: x", "failed: x"),
        ("ok", "ok"),
    ],
)
def test_old_activity_results_read_in_words(old, new):
    line = {
        "at": "2026-01-01T00:00:00+00:00",
        "seconds": 1,
        "actor": "you",
        "command": "x",
    }
    assert state.Activity(**line, changed={}, result=old).result == new


def test_a_file_has_a_sha256(tmp_path):
    (tmp_path / "a").write_bytes(b"abc")
    assert file_sha256(tmp_path / "a") == hashlib.sha256(b"abc").hexdigest()


def test_a_lock_says_who_holds_it_and_forgets_the_holder_before(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "PATIENCE", 0)
    path = tmp_path / "edit.lock"
    with ThreadPoolExecutor(1) as other:
        for holder, words in (("The draft render runs.", None), ("", state.BUSY)):
            holding = locked(path, holder=holder)
            other.submit(holding.__enter__).result()
            with pytest.raises(state.Busy) as refused, locked(path):
                pass
            assert str(refused.value) == (words or holder)
            other.submit(holding.__exit__, None, None, None).result()


@pytest.mark.parametrize(
    ("message", "shown"),
    [
        (
            "Gone. Fix: connect the drive, or open it with: pmag open <path>",
            "Gone. Fix: connect the drive",
        ),
        (
            "Stray. Fix: move it out of the way, then run pmag chat again.",
            "Stray. Fix: move it out of the way.",
        ),
        ("No beat. Fix: pmag song <file>", "No beat."),
        (
            "c1: a. Fix: pmag scan; c2: b. Fix: connect it",
            "c1: a.; c2: b. Fix: connect it",
        ),
        ("A. Fix: see pmag status Fix: wait", "A. Fix: wait"),
        (
            "Unknown. Fix: choose from x, y (pmag technique list)",
            "Unknown. Fix: choose from x, y",
        ),
    ],
)
def test_the_page_loses_only_the_advice_that_names_a_command(message, shown):
    assert for_page(message) == shown


def test_a_file_that_disappears_while_sizes_are_read_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "kept").write_bytes(b"12")
    listed = [tmp_path / "kept", tmp_path / "gone"]
    monkeypatch.setattr(Path, "rglob", lambda self, pattern: iter(listed))
    monkeypatch.setattr(Path, "is_file", lambda self: True)
    assert state._bytes_in(tmp_path) == 2
