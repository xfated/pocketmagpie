import json
import os
from pathlib import Path

import pytest
from helpers import pmag
from test_song import tone
from test_sound_timeline import Fake
from typer.testing import CliRunner

from pocketmagpie import song, state
from pocketmagpie.cli import app
from pocketmagpie.songs import songs
from pocketmagpie.sound import timeline
from pocketmagpie.sound.library import sounds
from pocketmagpie.state import Config, config_path

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    grid = [n / 2 for n in range(32)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))
    return tmp_path / "home"


@pytest.fixture
def fake_classifier(home, monkeypatch):
    fake = Fake()
    monkeypatch.setitem(timeline.CLASSIFIERS, "fake", lambda: fake)
    Config(sound_classifier="fake").save(config_path())
    return fake


def run(*args, claude=False):
    env = {"PMAG_ACTOR": "claude"} if claude else {}
    return CliRunner().invoke(app, [*map(str, args)], env=env)


def keep_song(name="clicks", *options):
    assert run("songs", "add", CLICKS, "--name", name, *options).exit_code == 0


def test_describe_adds_tags_and_a_description_and_leaves_the_licence(home, tmp_path):
    keep_song("tune", "--licence", "by", "--cleared")
    pmag("sounds", "make", "whoosh", "--name", "w1")
    record = Path.home() / ".pocketmagpie/songs/tune.json"
    assert "tags" not in record.read_text()
    said = pmag("songs", "describe", "tune", "--tag", "Beach", "--tag", "calm")
    assert said["tags"] == ["beach", "calm"]
    said = pmag(
        *("songs", "describe", "tune", "--tag", "beach", "--tag", "slow"),
        *("--description", "A slow song"),
    )
    assert (said["tags"], said["description"]) == (
        ["beach", "calm", "slow"],
        "A slow song",
    )
    cleared = run("songs", "describe", "tune", "--clear-tags", claude=True)
    assert cleared.exit_code == 0
    assert json.loads(run("songs", "list", "--json").stdout)["songs"][0]["tags"] == []
    sound = pmag("sounds", "describe", "w1", "--tag", "air", "--description", "swish")
    assert (sound["tags"], sound["description"]) == (["air"], "swish")
    row = json.loads(run("songs", "list", "--json").stdout)["songs"][0]
    assert (row["licence"], row["cleared"]) == ("by", True)
    for bad in [["--tag", "no/slash"], ["--tag", "x" * 31], ["--description", "a\nb"]]:
        assert run("songs", "describe", "tune", *bad).exit_code != 0
    many = [part for n in range(13) for part in ("--tag", f"t{n}")]
    assert "at most 12" in run("sounds", "describe", "w1", *many).stderr


def test_listen_saves_what_was_heard_once_and_again_on_request(home, fake_classifier):
    keep_song("tune")
    kept_with = fake_classifier.calls
    first = pmag("songs", "listen", "tune")
    assert first["heard"] == ["laughter", "music"]
    assert fake_classifier.calls == kept_with + 1
    pmag("songs", "listen", "tune")
    assert fake_classifier.calls == kept_with + 1
    pmag("songs", "listen", "tune", "--again")
    assert fake_classifier.calls == kept_with + 2
    pmag("sounds", "make", "tick", "--name", "t1")
    assert pmag("sounds", "listen", "t1")["heard"] == ["laughter", "music"]
    assert sounds.check("t1")


def test_listen_leaves_the_library_free_while_it_classifies(
    home, fake_classifier, monkeypatch
):
    keep_song("tune")
    pmag("sounds", "make", "tick", "--name", "t1")
    free: list[bool] = []

    def classify(wav):
        for library in (songs, sounds):
            lock = state._flock(library.lock)
            free.append(lock is not None)
            if lock is not None:
                os.close(lock)
        return []

    monkeypatch.setattr(fake_classifier, "classify", classify)
    pmag("songs", "listen", "tune")
    pmag("sounds", "listen", "t1")
    assert free == [True, True, True, True]


def test_listen_without_the_classifier_says_how_to_fix_it(home, monkeypatch):
    keep_song("tune")
    monkeypatch.setattr("sys.platform", "linux")
    failed = run("songs", "listen", "tune")
    assert (failed.exit_code, "Fix:" in failed.stderr) == (1, True)


def test_recommend_ranks_by_field_and_filters(home):
    keep_song("tune", "--licence", "by", "--cleared")
    assert run("songs", "add", tone(home / "b.flac"), "--name", "beachy").exit_code == 0
    pmag("sounds", "make", "whoosh", "--name", "wave")
    pmag("sounds", "make", "tick", "--name", "tock", "--seed", "2")
    pmag("sounds", "tag", "tock", "beach")
    pmag("songs", "describe", "tune", "--tag", "beaches", "--description", "calm sea")
    pmag("sounds", "describe", "wave", "--tag", "sea")
    pmag("sounds", "add", CLICKS, "--name", "ref", "--not-cleared")
    pmag("sounds", "describe", "ref", "--tag", "beach", "--tag", "sea")
    found = pmag("recommend", "beach", "the", "sea")
    names = [row["name"] for row in found["recommended"]]
    assert names == ["ref", "tune", "tock", "wave", "beachy"]
    rows = {row["name"]: row for row in found["recommended"]}
    assert [rows[name]["score"] for name in names] == [6, 5, 3, 3, 1]
    assert rows["tune"]["matched"] == {"tags": ["beach"], "description": ["sea"]}
    assert rows["ref"]["posting"] == "reference only"
    assert rows["tune"]["posting"] == "cleared"
    assert rows["beachy"]["posting"] == "unknown"
    assert {"kind": "song", "name": "tune"} in found["not_heard"]
    assert {"kind": "song", "name": "beachy"} in found["not_described"]
    assert {"kind": "song", "name": "tune"} not in found["not_described"]

    def only(*options):
        return [
            r["name"]
            for r in pmag("recommend", "beach", "sea", *options)["recommended"]
        ]

    assert only("--sounds") == ["ref", "tock", "wave"]
    assert only("--songs") == ["tune", "beachy"]
    assert only("--cleared") == ["tune", "tock", "wave"]
    assert only("--count", 1) == ["ref"]
    assert pmag("recommend", "zzzz")["recommended"] == []


def test_an_empty_description_clears_it(home):
    pmag("sounds", "make", "whoosh", "--name", "w1")
    pmag("sounds", "describe", "w1", "--description", "swish")
    for empty in ["", "   "]:
        pmag("sounds", "describe", "w1", "--description", "swish")
        said = pmag("sounds", "describe", "w1", "--description", empty)
        assert said["description"] is None


def test_a_tag_of_short_words_is_found_when_named_whole(home):
    pmag("sounds", "make", "whoosh", "--name", "w1")
    pmag("sounds", "describe", "w1", "--tag", "lo-fi", "--tag", "dj")
    found = pmag("recommend", "some", "LO-FI", "dj")["recommended"]
    assert found[0]["matched"] == {"tags": ["lo-fi", "dj"]}
    assert pmag("recommend", "fi", "lo")["recommended"] == []
    pmag("sounds", "describe", "w1", "--tag", "a", "--tag", "the")
    assert pmag("recommend", "a", "dj", "for", "the")["recommended"][0]["matched"] == {
        "tags": ["dj"]
    }


def test_a_linked_sound_record_is_not_cleared(home, tmp_path):
    pmag("sounds", "make", "whoosh", "--name", "swish")
    record = Path.home() / ".pocketmagpie/sounds/swish.json"
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text('{"cleared": true}')
    record.unlink()
    record.symlink_to(elsewhere)
    assert pmag("recommend", "swish")["recommended"][0]["posting"] == "reference only"


def test_listen_refuses_when_the_sound_changes_while_it_is_heard(
    home, fake_classifier, monkeypatch
):
    pmag("sounds", "make", "tick", "--name", "t1")
    wav = sounds.check("t1")
    heard = fake_classifier.classify

    changes = [
        lambda: os.utime(wav, ns=(1, 1)),
        lambda: wav.rename(wav.with_suffix(".aif")),
    ]

    def classify(path):
        changes[0]()
        return heard(path)

    monkeypatch.setattr(fake_classifier, "classify", classify)
    for _ in range(2):
        failed = run("sounds", "listen", "t1")
        assert (failed.exit_code, "Fix: run listen again" in failed.stderr) == (1, True)
        changes.pop(0)
    assert pmag("sounds", "list")["sounds"][0].get("heard") is None


def test_an_unreadable_sound_record_is_left_alone_and_not_cleared(home):
    pmag("sounds", "add", CLICKS, "--name", "ref", "--licence", "by", "--not-cleared")
    record = Path.home() / ".pocketmagpie/sounds/ref.json"
    original = record.read_text()
    broken = original.replace("}", ', "tags": ["Beach"]}')
    record.write_text(broken)
    for command in [
        ("sounds", "describe", "ref", "--tag", "sea"),
        ("sounds", "tag", "ref", "air"),
    ]:
        failed = run(*command)
        assert (failed.exit_code, "Fix:" in failed.stderr) == (1, True)
    assert record.read_text() == broken
    row = pmag("sounds", "list")["sounds"][0]
    assert row["cleared"] is False
    assert pmag("recommend", "ref", "--cleared")["recommended"] == []
