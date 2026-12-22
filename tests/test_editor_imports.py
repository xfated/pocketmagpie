import shutil
import subprocess
from functools import partial
from pathlib import Path

import pytest
from contracts.checks import make_picture
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.song import song_path
from pocketmagpie.songs import take
from pocketmagpie.state import open_folder

SYNTHETIC = Path(__file__).parent / "synthetic"
CUBE = "LUT_3D_SIZE 2\n" + "\n".join(
    f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)
)


@pytest.fixture
def outside(tmp_path):
    place = tmp_path / "private"
    place.mkdir()
    (place / "photo.png").write_bytes(b"not a picture")
    (place / "look.cube").write_text(CUBE)
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", place / "memo.wav"],
        check=True,
    )
    return place


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def library_files(tmp_path):
    return sorted((tmp_path / "home/.pocketmagpie").glob("*/*"))


def pmag(*args):
    return CliRunner().invoke(app, list(map(str, args)))


@pytest.mark.parametrize(
    ("command", "file", "ask"),
    [
        (["pictures", "add"], "photo.png", "pictures add <file>"),
        (["sounds", "add"], "memo.wav", "sounds add <file>"),
        (["songs", "add"], "memo.wav", "songs add <file>"),
        (
            ["luts", "add", "--kind", "look"],
            "look.cube",
            "luts add <file> --kind <kind>",
        ),
    ],
)
def test_claude_can_not_add_a_picture_sound_song_or_lut(
    command, file, ask, outside, tmp_path, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    before = library_files(tmp_path)
    result = pmag(*command, outside / file)
    assert result.exit_code == 1
    assert "Only the user adds" in result.stderr
    assert f"ask the user to type /{ask} in the pmag pane" in result.stderr
    assert f"or run pmag {ask} in their own terminal" in result.stderr
    assert library_files(tmp_path) == before


def test_the_user_can_still_add_them(outside, tmp_path):
    assert (
        "Only the user adds"
        not in pmag("pictures", "add", outside / "photo.png").stderr
    )
    assert pmag("sounds", "add", outside / "memo.wav").exit_code == 0
    assert pmag("luts", "add", outside / "look.cube", "--kind", "look").exit_code == 0
    added = [path for path in library_files(tmp_path) if path.suffix != ".json"]
    assert len(added) == 2


@pytest.mark.parametrize("typed", ["~/clip", "~draft"])
@pytest.mark.parametrize(
    ("command", "suffix", "make"),
    [
        (["luts", "add", "--kind", "look"], ".cube", lambda to: to.write_text(CUBE)),
        (["sounds", "add"], ".flac", partial(shutil.copy, SYNTHETIC / "clicks.flac")),
        (["pictures", "add"], ".png", make_picture),
        (
            ["reference", "add"],
            ".mp4",
            partial(shutil.copy, SYNTHETIC / "landscape.mp4"),
        ),
    ],
    ids=["luts", "sounds", "pictures", "reference"],
)
def test_a_file_typed_with_a_tilde_is_added(
    command, suffix, make, typed, folder, tmp_path, monkeypatch
):
    home, elsewhere = tmp_path / "home", tmp_path / "elsewhere"
    home.mkdir(exist_ok=True)
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    make(
        (home if typed.startswith("~/") else elsewhere) / f"{Path(typed).name}{suffix}"
    )

    result = pmag(*command, f"{typed}{suffix}", "--name", "mine")

    assert result.exit_code == 0, result.stderr


def test_claude_can_take_a_song_only_from_inside_the_open_folder(
    folder, outside, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    result = pmag("song", outside / "memo.wav")
    assert result.exit_code == 1
    assert "inside the open folder" in result.stderr
    assert not song_path(folder).exists()


def test_claude_learns_nothing_about_paths_outside_the_open_folder(
    folder, outside, monkeypatch
):
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    (folder.root / "link.wav").symlink_to(outside / "memo.wav")
    messages = {
        pmag("song", path).stderr
        for path in (
            outside / "memo.wav",
            outside / "missing.wav",
            folder.root / "link.wav",
            folder.root / "../private/missing.wav",
        )
    }
    assert len(messages) == 1
    assert "inside the open folder" in messages.pop()


def test_a_relative_song_is_read_from_the_root_of_the_open_folder_for_claude(
    folder, outside, tmp_path, monkeypatch
):
    desk = folder.root / "desk"
    desk.mkdir()
    (folder.root / "trail.wav").write_bytes((outside / "memo.wav").read_bytes())
    monkeypatch.chdir(desk)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([0.5], [0.5]))
    result = pmag("song", "trail.wav")
    assert result.exit_code == 0, result.stderr
    assert song_path(folder).exists()


def test_a_relative_path_tells_claude_nothing_about_what_is_outside(
    folder, outside, monkeypatch
):
    (folder.root / "link.wav").symlink_to(outside / "memo.wav")
    (folder.root / "dead.wav").symlink_to(outside / "missing.wav")
    (folder.root / "away").symlink_to(outside)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    paths = [
        *("../private/memo.wav", "../private/missing.wav"),
        *("link.wav", "dead.wav", "away/memo.wav", "away/missing.wav"),
        *(outside / "memo.wav", outside / "missing.wav"),
    ]
    messages = {pmag("song", path).stderr for path in paths}
    assert len(messages) == 1
    assert "inside the open folder" in messages.pop()
    assert not song_path(folder).exists()


def test_a_link_inside_the_folder_to_a_file_outside_is_refused(
    folder, outside, monkeypatch
):
    (folder.root / "memo.wav").symlink_to(outside / "memo.wav")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    result = pmag("song", folder.root / "memo.wav")
    assert result.exit_code == 1
    assert "inside the open folder" in result.stderr
    assert not song_path(folder).exists()


def test_claude_can_copy_a_song_from_inside_the_open_folder(
    folder, outside, monkeypatch
):
    (folder.root / "memo.wav").write_bytes((outside / "memo.wav").read_bytes())
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([0.5], [0.5]))
    take(folder, folder.root / "memo.wav", None)
    assert song_path(folder).is_file()
