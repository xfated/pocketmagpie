import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.project import change_settings, project_folder
from pocketmagpie.song import Bar, Beats, Song
from pocketmagpie.sound import onsets
from pocketmagpie.sound.onsets import song_hits
from pocketmagpie.state import FolderSettings, HitsSettings, UserError, open_folder

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"
KICKS = [0.251 + 2 * number for number in range(6)]


def pmag(*args):
    return CliRunner().invoke(app, args)


def song_with_beats(folder, first):
    beats = [first + 0.5 * number for number in range(32)]
    bars = [Bar(start=0, end=16, energy=0.1, band="low")]
    Song(duration=16, beats=beats, downbeats=beats[::4], bars=bars).save(
        project_folder(folder) / "beats.json"
    )


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    (project_folder(folder) / "audio").mkdir(parents=True)
    shutil.copy(CLICKS, project_folder(folder) / "audio/song.flac")
    song_with_beats(folder, 0)
    return folder


def test_a_beat_split_in_four_names_a_sixteenth_and_nothing_between_steps():
    beats = Beats([0, 0.5, 1.0, 1.5], 30, 4)
    assert beats.name(1.125) == "2.25b"
    assert beats.name(1.2) is None


def test_a_beat_split_in_three_names_thirds():
    beats = Beats([0, 0.6, 1.2], 30, 3)
    assert beats.name(0.8) == "1.33333b"
    assert beats.name(0.3) is None


def test_hits_are_the_clicks_as_loud_as_the_median_and_are_kept_for_next_time(
    folder, monkeypatch
):
    heard = song_hits(folder)
    assert [each.at for each in heard if each.band == "low"] == pytest.approx(
        KICKS, abs=0.01
    )
    assert 15 < len(heard) < 40

    def refuse(path):
        raise AssertionError("decoded again")

    monkeypatch.setattr(onsets, "decode_song", refuse)
    assert song_hits(folder) == heard


def test_a_higher_least_db_keeps_only_the_kicks(folder):
    FolderSettings(hits=HitsSettings(least_db=8)).save(folder.state / "folder.json")
    assert {each.band for each in song_hits(folder)} == {"low"}


def test_hits_need_a_song(tmp_path):
    (tmp_path / "Bare").mkdir()
    with pytest.raises(UserError, match="pmag song"):
        song_hits(open_folder(tmp_path / "Bare"))


def test_hits_are_listed_in_reel_seconds_with_their_step_names(folder):
    FolderSettings(hits=HitsSettings(least_db=8)).save(folder.state / "folder.json")
    song_with_beats(folder, 0.125)
    change_settings(folder, {"song": {"start": 2.125}})
    result = pmag("hits", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert (found["song_start"], found["steps_per_beat"]) == (2.125, 4)
    first = found["hits"][0]
    assert (first["at"], first["beat"], first["step"], first["band"]) == (
        pytest.approx(0.126, abs=0.01),
        "0.25b",
        "1/4",
        "low",
    )
    assert len(found["hits"]) == 5


def test_a_hit_off_every_step_has_no_beat_name_and_hits_can_be_limited(folder):
    FolderSettings(hits=HitsSettings(least_db=8)).save(folder.state / "folder.json")
    song_with_beats(folder, 0.06)
    found = json.loads(pmag("hits", "--from", "1.9", "--to", "4.5", "--json").stdout)
    assert [(each["beat"], each["step"]) for each in found["hits"]] == [(None, None)] * 2
    assert [round(each["at"]) for each in found["hits"]] == [2, 4]


def test_the_steps_per_beat_name_thirds_in_the_hits(folder):
    FolderSettings(hits=HitsSettings(least_db=8)).save(folder.state / "folder.json")
    song_with_beats(folder, 0.251 - 1 / 6)
    change_settings(folder, {"song": {"steps_per_beat": 3}})
    first = json.loads(pmag("hits", "--json").stdout)["hits"][0]
    assert (first["beat"], first["step"]) == ("0.333333b", "1/3")


def test_the_plain_output_is_a_line_for_each_hit(folder):
    FolderSettings(hits=HitsSettings(least_db=8)).save(folder.state / "folder.json")
    lines = pmag("hits", "--to", "4.5").stdout.splitlines()[1:]
    assert [line.split()[0] for line in lines] == ["0.251", "2.251", "4.252"]
