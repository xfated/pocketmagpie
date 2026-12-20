import json
from datetime import UTC, datetime
from pathlib import Path

from typer.testing import CliRunner

from pocketmagpie import songs
from pocketmagpie.cli import app
from pocketmagpie.scan import scan
from pocketmagpie.songs import KeptSong
from pocketmagpie.state import open_folder


def library():
    return Path.home() / ".pocketmagpie/songs"


def keep_cheaply(name, *, sound_hash="sha256:a", cut_from=None, cut_from_hash=None):
    library().mkdir(parents=True, exist_ok=True)
    (library() / f"{name}.flac").write_bytes(f"sound of {name}".encode())
    KeptSong(
        source=f"{name}.flac",
        added=datetime.now(UTC),
        sound_hash=sound_hash,
        length=3,
        beats=[],
        downbeats=[],
        bands="",
        cut_from=cut_from,
        cut_from_hash=cut_from_hash,
    ).save(library() / f"{name}.json")


def remove(name, *, code=0):
    result = CliRunner().invoke(app, ["songs", "remove", name, "--json"])
    assert result.exit_code == code, result.stderr
    return json.loads(result.stdout) if code == 0 else result.stderr


def test_removing_a_song_deletes_its_sound_and_record_only():
    keep_cheaply("tune")
    keep_cheaply("other", sound_hash="sha256:b")
    (library() / "notes.txt").write_text("x")
    assert remove("tune") == {
        "removed": "tune",
        "files": ["tune.flac", "tune.json"],
        "cut_copies": [],
        "left": [],
    }
    assert sorted(each.name for each in library().iterdir()) == [
        "notes.txt",
        "other.flac",
        "other.json",
    ]


def test_an_editor_session_cannot_remove_a_song(monkeypatch):
    keep_cheaply("tune")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    assert "/songs remove tune" in remove("tune", code=1)
    assert (library() / "tune.flac").exists()
    assert (library() / "tune.json").exists()


def test_an_unknown_name_is_refused():
    keep_cheaply("tune")
    assert "There is no song called nope" in remove("nope", code=1)
    assert (library() / "tune.flac").exists()


def test_a_song_whose_record_cannot_be_read_is_still_removed():
    keep_cheaply("tune")
    (library() / "tune.json").write_text("not json")
    assert remove("tune")["files"] == ["tune.flac", "tune.json"]
    assert list(library().iterdir()) == []


def test_a_record_that_is_a_link_is_left_and_named(tmp_path):
    keep_cheaply("tune")
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    (library() / "tune.json").unlink()
    (library() / "tune.json").symlink_to(target)
    found = remove("tune")
    assert (found["files"], found["left"]) == (["tune.flac"], ["tune.json"])
    assert target.read_text() == "{}"
    assert (library() / "tune.json").is_symlink()


def test_cut_copies_stay_and_are_listed():
    keep_cheaply("tune", sound_hash="sha256:whole")
    keep_cheaply("tune_cut", sound_hash="sha256:part", cut_from_hash="sha256:whole")
    assert remove("tune")["cut_copies"] == ["tune_cut"]
    assert songs.songs.names() == ["tune_cut"]


def test_a_project_keeps_its_copy_but_loses_the_library_facts(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    scan(folder)
    keep_cheaply("tune")
    songs.take_kept(folder, "tune")
    assert songs.placed(folder) is not None
    remove("tune")
    assert (folder.state / "project/audio/song.flac").read_bytes() == b"sound of tune"
    assert songs.placed(folder) is None


def test_a_song_that_is_a_link_goes_and_its_target_stays(tmp_path):
    keep_cheaply("tune")
    target = tmp_path / "real.flac"
    target.write_bytes(b"real")
    (library() / "tune.flac").unlink()
    (library() / "tune.flac").symlink_to(target)
    remove("tune")
    assert target.read_bytes() == b"real"
    assert not (library() / "tune.flac").is_symlink()
    assert not (library() / "tune.json").exists()


def test_a_whole_song_with_an_unreadable_record_still_lists_its_cut_copy():
    keep_cheaply("tune", sound_hash="sha256:whole")
    keep_cheaply("tune_cut", sound_hash="sha256:part", cut_from="tune")
    (library() / "tune.json").write_text("not json")
    assert remove("tune")["cut_copies"] == ["tune_cut"]


def test_a_folder_named_like_the_sound_is_refused_without_its_path():
    keep_cheaply("tune")
    (library() / "tune.flac").unlink()
    (library() / "tune.flac").mkdir()
    message = remove("tune", code=1)
    assert "tune.flac is not a file" in message
    assert str(library()) not in message
    assert (library() / "tune.flac").is_dir()
    assert (library() / "tune.json").exists()
