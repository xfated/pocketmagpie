import json
import subprocess

import pytest
from typer.testing import CliRunner

from pocketmagpie import song, songs
from pocketmagpie.cli import app
from pocketmagpie.reference import references_folder
from pocketmagpie.render import song_warnings
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder
from pocketmagpie.tools import find_tool


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    scan(folder)
    return folder


@pytest.fixture(autouse=True)
def beats(monkeypatch):
    grid = [n / 2 for n in range(8)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))


def add_reference(folder, name="canada"):
    target = references_folder(folder) / f"{name}.mp4"
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            find_tool("ffmpeg"),
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=d=2:s=160x120:r=10",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440:d=2",
            "-shortest",
            "-pix_fmt",
            "yuv420p",
            target,
        ],
        check=True,
    )


def pmag(*args, code=0):
    result = CliRunner().invoke(app, ["song", *map(str, args), "--json"])
    assert result.exit_code == code, result.stderr
    return json.loads(result.stdout) if code == 0 else result.stderr


def test_reference_song_is_kept_and_placed_with_its_reference(folder):
    add_reference(folder)
    found = pmag("--reference", "canada", "--name", "hit")
    assert found["kept"]["name"] == "hit"
    assert found["kept"]["from_reference"] == "canada"
    assert songs.read_kept(songs.songs.path("hit")).from_reference == "canada"
    assert songs.list_songs()[0]["from_reference"] == "canada"


def test_a_song_kept_before_learns_its_reference(folder):
    add_reference(folder)
    file = folder.root / "again.mp4"
    file.write_bytes((references_folder(folder) / "canada.mp4").read_bytes())
    pmag(file, "--name", "plain")
    assert songs.read_kept(songs.songs.path("plain")).from_reference is None
    pmag("--reference", "canada")
    assert songs.read_kept(songs.songs.path("plain")).from_reference == "canada"


def test_an_unknown_reference_is_refused_with_a_fix(folder):
    error = pmag("--reference", "nothing", code=1)
    assert "no reference called nothing. Fix:" in error


@pytest.mark.parametrize("other", ["--kept", "file"])
def test_a_reference_cannot_be_combined(folder, other):
    add_reference(folder)
    extra = ["--kept", "x"] if other == "--kept" else [folder.root / "a.mp4"]
    result = CliRunner().invoke(
        app, ["song", "--reference", "canada", *map(str, extra)]
    )
    assert result.exit_code != 0
    assert "--reference goes without a file or --kept" in result.output + result.stderr


def test_a_render_warns_to_tag_the_reference_song(folder):
    assert song_warnings(folder) == []
    add_reference(folder)
    pmag("--reference", "canada")
    [note] = song_warnings(folder)
    assert note == (
        "The song is from the reference canada: tag that song when you post "
        "(TikTok: use song)."
    )


def test_a_cut_copy_keeps_its_reference(folder):
    add_reference(folder)
    pmag("--reference", "canada", "--name", "full")
    made = pmag("--cut", "0.5-1", "--name", "short")["kept"]
    assert made["name"] == "short"
    assert made["from_reference"] == "canada"
