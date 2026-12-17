import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from typer.testing import CliRunner

from pocketmagpie import cli, pipeline, state
from pocketmagpie.assemble import assemble_step
from pocketmagpie.cli import app
from pocketmagpie.outings import (
    Entry,
    Outing,
    Outings,
    change_settings,
    load_outings,
    rename,
)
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
    locked,
    note_change,
    recorded,
)


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Trip"
    root.mkdir()
    return Folder(root)


@pytest.fixture
def pmag(tmp_path, monkeypatch):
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
    folders[5].rename(tmp_path / "away")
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


@pytest.fixture
def outing(pmag, folder):
    pmag("open", folder.root)
    outing = Outing(id="day", label="", date="2027-03-04", files=[])
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    return outing


def test_every_command_is_logged(pmag, folder, outing, monkeypatch):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("outings", "rename", "day", "Ocean Beach")
    assert pmag("outings", "rename", "lake", "x").exit_code == 1
    pmag("status", "--help")
    with (folder.state / "activity.jsonl").open("a") as file:
        file.write("half a li")
    monkeypatch.setenv("PMAG_ACTOR", "Claude")
    assert "PMAG_ACTOR is 'Claude'" in pmag("status").stderr
    monkeypatch.delenv("PMAG_ACTOR")
    assert pmag("outings", "rename", "lake", "--", "--help").exit_code == 1
    assert pmag("outings", "rename", "lake", "\udcff").exit_code == 1
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "status", lambda folder: os.stat("/dev/null/x"))
        assert pmag("status").exit_code == 1
    opened, renamed, failed, _, odd, broken = activities(folder)
    assert odd.command == r"outings rename lake '\udcff'"
    assert broken.result.startswith("NotADirectoryError")
    assert (opened.actor, opened.command) == ("you-terminal", f"open {folder.root}")
    assert (renamed.actor, renamed.result) == ("claude", "ok")
    assert renamed.command == "outings rename day 'Ocean Beach'"
    assert next(iter(renamed.changed)) == "outings.json"
    assert (failed.changed, failed.result[:27]) == ({}, "UserError: No single outing")


@pytest.mark.parametrize("link", [os.symlink, os.link])
def test_the_log_is_never_written_through_a_link(pmag, folder, outing, link, tmp_path):
    other = tmp_path / "original"
    other.write_text("safe")
    (folder.state / "activity.jsonl").unlink()
    link(other, folder.state / "activity.jsonl")
    result = pmag("status")
    assert (result.exit_code, "log can't be written" in result.stderr) == (0, True)
    assert other.read_text() == "safe"


def test_why_names_the_command_that_changed_something(pmag, folder, outing):
    place = folder.state / "outings/day"
    place.mkdir(parents=True)
    with recorded("too early"):
        (place / "shots.json").write_text("{}")
        note_change(place / "shots.json")
        assemble_step(folder, outing).run(lambda: (None, []))

        def work():
            change_settings(folder, outing, {"pacing": {"low": "1 bar"}})
            return None, []

        song_step(folder, outing).run(work)
    with pytest.MonkeyPatch.context() as patch, recorded("other"):
        change_settings(folder, outing, {"song": {"downbeat_offset": 2}})
        patch.setenv("PMAG_ACTOR", "claude")
        with recorded("set day song.start=5"):
            change_settings(folder, outing, {"song": {"start": 5}})
    (place / "shots.json").write_text("{ }")
    answer = json.loads(pmag("why", "day", "assemble", "--json").stdout)
    assert (answer["actor"], answer["status"]) == ("you-terminal", "blocked")
    causes = {cause["input"]: cause["command"] for cause in answer["causes"]}
    last = "set day song.start=5"
    assert causes == {
        "settings.pacing": "too early",
        "settings.song": last,
        "shots.json": None,
    }
    shown = pmag("why", "day", "assemble").stdout
    assert "shots.json changed, but the log doesn't show how" in shown
    assert f"by claude: pmag {last}" in shown
    assert "It last ran at 20" in shown
    shown = pmag("why", "day", "song").stdout
    assert "song.downbeat_offset changed at" in shown
    assert pmag("why", "day", "draft").stdout.count("\n") == 1
    assert "Choose from: scan, outings" in pmag("why", "day", "sing").stderr
    with recorded("scan"):
        library = folder.state / "library.json"
        scan_step(folder).run(lambda: (note_change(library), []))
    (folder.root / "new.mp4").write_text("")
    assert "doesn't show how" in pmag("why", "day", "scan").stdout

    pmag("outings", "rename", "day", "lake")
    pmag("outings", "rename", "lake", "Lake!")
    with recorded("new day"):
        both = [*load_outings(folder).outings, outing]
        Outings(outings=both, ungrouped=[]).save(folder.state / "outings.json")
        change_settings(folder, outing, {"song": {"start": 7}})
    assert f"claude: pmag {last}" in pmag("why", "lake", "assemble").stdout


def test_why_blames_a_command_for_clips_only_if_it_moved_them(pmag, folder, outing):
    files = [Entry(id=f"f_{n}", path=f"{n}.mp4") for n in range(2)]
    days = [
        Outing(id=id, label="", date="2027-03-04", files=[file])
        for id, file in zip(("day", "two"), files, strict=True)
    ]
    Outings(outings=days, ungrouped=[]).save(folder.state / "outings.json")
    facts = {"copies": [], "kind": "video", "camera": "phone"}
    library = [
        File(**entry.model_dump(), **facts, clip=f"c00{n}")
        for n, entry in enumerate(files)
    ]
    Library(files=library).save(folder.state / "library.json")
    since = datetime.now().astimezone()

    def cause(name, outing="two"):
        return pipeline._cause(activities(folder), outing, name, since).command

    pmag("outings", "rename", "day", "lake")
    assert (cause("c001"), cause("clips"), cause("c001", "lake")) == (None, None, None)
    pmag("outings", "merge", "two", "lake")
    assert (cause("c001"), cause("clips")) == ("outings merge two lake",) * 2


def test_only_one_command_at_a_time_changes_something(
    pmag, folder, outing, monkeypatch
):
    monkeypatch.setattr(state, "PATIENCE", 0)
    edit, video = (
        folder.state / f"outings/day/stamps/{n}.lock" for n in ("edit", "video")
    )
    for lock in (folder.state / "stamps/edit.lock", video):
        with ThreadPoolExecutor(1) as other:
            holding = locked(lock)
            other.submit(holding.__enter__).result()
            result = pmag("outings", "rename", "day", "lake")
            assert (result.exit_code, "still working" in result.stderr) == (3, True)
            other.submit(holding.__exit__, None, None, None).result()
    with locked(edit), locked(edit):
        pass
    monkeypatch.setattr(state, "PATIENCE", 5)
    with ThreadPoolExecutor(1) as other:
        with locked(edit):
            waiting = other.submit(change_settings, folder, outing, {"length": 5})
            time.sleep(0.1)
            rename(folder, "day", "lake")
        assert "has a new name" in str(waiting.exception())
    assert not edit.exists()


def test_a_busy_outing_and_another_folder_while_a_command_runs(
    pmag, folder, outing, tmp_path, monkeypatch
):
    def busy(folder, outing):
        (tmp_path / "other").mkdir()
        new = Config(active_folder=tmp_path / "other")
        new.save(tmp_path / "home/.pocketmagpie/config.json")
        raise Busy("busy")

    monkeypatch.setattr(cli, "make_proxies", busy)
    assert pmag("proxies", "day").exit_code == 3
    assert activities(folder)[-1].command == "proxies day"
    with pytest.raises(UserError, match="a: busy\nb: bad") as mixed:
        cli._fail({"a": Busy("busy"), "b": UserError("bad")})
    assert mixed.value.code == 1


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
    cli._print_json({"outings": {str(n): {"song": "x" * 50} for n in range(400)}})
    shown = json.loads(capsys.readouterr().out)
    assert shown["outings"]["0"] == {"song": "x" * 50}
    cli._print_json({"bands": "low " * 3000})
    assert len(capsys.readouterr().out) < cli.LIMIT


def test_options_before_a_subcommand_are_refused(pmag, folder, outing):
    result = pmag("outings", "--dry-run", "rename", "day", "lake")
    assert (result.exit_code, "after rename" in result.stderr) == (2, True)
    assert load_outings(folder).outings == [outing]


@pytest.mark.parametrize(
    "command",
    [
        "scan",
        "outings",
        "outings --regroup --yes",
        "outings rename day lake",
        "outings merge day other",
        "proxies",
        "analyse day",
        "song day tune.mp3",
        "assemble day",
        "render day --final",
        "make-reel day --length 5",
    ],
)
def test_a_dry_run_changes_nothing(pmag, folder, outing, command):
    other = outing.model_copy(update={"id": "other"})
    both = Outings(outings=[outing, other], ungrouped=[])
    both.save(folder.state / "outings.json")
    (folder.root / "a.mov").write_bytes(b"not a video")
    (folder.state / "outings/day").mkdir(parents=True)
    (folder.state / "outings/day/notes.md").write_text("mine")

    def saved():
        files = [path for path in folder.root.rglob("*") if path.is_file()]
        return {p: p.read_bytes() for p in files if p.name != "activity.jsonl"}

    before = {p: v for p, v in saved().items() if p.suffix != ".lock"}
    result = pmag(*command.split(), "--dry-run")
    assert (result.exit_code, result.stderr) == (0, "")
    assert {p: v for p, v in saved().items() if p.suffix != ".lock"} == before
    if command == "scan":
        shown = "It would run:\n  scan: missing (never run)\n  outings: blocked"
        assert result.stdout.startswith(shown)


def test_a_folder_called_outings_is_locked_inside_itself(tmp_path):
    (tmp_path / "outings").mkdir()
    folder = Folder(tmp_path / "outings")
    with locked(folder.state / "stamps/edit.lock"):
        assert [path.name for path in tmp_path.iterdir()] == ["outings"]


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
