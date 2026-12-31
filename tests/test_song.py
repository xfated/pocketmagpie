import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import torch
from helpers import ffmpeg
from pydantic import TypeAdapter, ValidationError
from test_song_join import write_wav
from typer.testing import CliRunner

from pocketmagpie import pipeline, reference, song, songs, state
from pocketmagpie.cli import app
from pocketmagpie.project import ProjectSettings, SongSettings
from pocketmagpie.scan import scan
from pocketmagpie.song import Waveform
from pocketmagpie.sound import library
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import find_tool, run_tool

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"
WEIGHTS = Path(torch.hub.get_dir(), "checkpoints/beat_this-final0.ckpt")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    scan(folder)
    return folder


def pmag(*args):
    result = CliRunner().invoke(app, ["song", *map(str, args), "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def kept_songs():
    result = CliRunner().invoke(app, ["songs", "list", "--json"])
    assert result.exit_code == 0, result.stderr
    return {row["name"]: row for row in json.loads(result.stdout)["songs"]}


def tone(path, frequency=440, seconds=3):
    path.parent.mkdir(parents=True, exist_ok=True)
    sine = f"sine=f={frequency}:d={seconds}"
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", sine, path],
        check=True,
    )
    return path


@pytest.fixture
def counted(monkeypatch):
    runs = []
    grid = [n / 2 for n in range(32)]
    monkeypatch.setattr(
        song, "find_beats", lambda samples: runs.append(1) or (grid, grid[::4])
    )
    return runs


@pytest.mark.skipif(not WEIGHTS.exists(), reason="needs: pmag models fetch")
def test_beats_and_bars_of_the_generated_song():
    raw = run_tool("ffmpeg", "-i", CLICKS, "-ar", str(song.RATE), "-f", "f32le")
    beats, downbeats = song.find_beats(np.frombuffer(raw, np.float32))
    assert beats == pytest.approx(np.arange(0.25, 16.3, 0.5), abs=0.04)
    assert downbeats == pytest.approx(np.arange(0.25, 16.3, 2), abs=0.04)


def test_a_song_from_a_video(folder, monkeypatch, tmp_path):
    video = tmp_path / "party.mov"
    tones = [
        "-f",
        "lavfi",
        "-i",
        "sine=f=300:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=f=900:d=2",
    ]
    options = [
        "-map",
        "0",
        "-map",
        "1",
        "-disposition:0",
        "0",
        "-disposition:1",
        "default",
    ]
    place = ["-metadata", "title=Home", "-c:a", "aac"]
    subprocess.run(
        [find_tool("ffmpeg"), "-v", "error", *tones, *options, *place, video],
        check=True,
    )
    before = video.read_bytes()
    monkeypatch.setattr(song, "find_beats", lambda samples: ([0.5, 1, 1.5], [0.5]))
    found = pmag(video)
    assert (found["beats"], found["bars"]) == (3, 2)
    # Some versions of ffmpeg keep the padding at the end of AAC sound.
    assert found["duration"] == pytest.approx(2, abs=0.05)
    assert video.read_bytes() == before

    copy = folder.artifacts / "audio/song.flac"
    assert b"Home" not in copy.read_bytes()
    raw = run_tool("ffmpeg", "-i", copy, "-ac", "1", "-f", "f32le")
    spectrum = np.abs(np.fft.rfft(np.frombuffer(raw, np.float32)[:48000]))
    loudest = Waveform.load(folder.artifacts / "waveform.json").peaks[50]
    assert loudest == pytest.approx(0.125, abs=0.01)
    assert spectrum.argmax() == pytest.approx(900, abs=1)

    assert pipeline.status(folder).project["song"].status == "ready"
    copy.write_bytes(CLICKS.read_bytes())
    step = pipeline.status(folder).project["song"]
    assert (step.status, step.reason) == ("stale", "changed: audio/song.flac")


def test_the_downbeat_offset_is_kept_for_the_next_song(folder, monkeypatch):
    grid = [n / 2 for n in range(32)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))
    pmag(CLICKS)
    assert song.load_song(folder).downbeats[:2] == [0, 2]
    settings = ProjectSettings(song=SongSettings(downbeat_offset=2))
    settings.save(folder.artifacts / "project.json")
    step = pipeline.status(folder).project["song"]
    assert (step.status, step.reason) == ("stale", "changed: song.downbeat_offset")
    pmag("--downbeat-offset", "1")
    assert song.load_song(folder).downbeats[:2] == [0.5, 2.5]
    other = folder.root / "other.flac"
    shutil.copy(CLICKS, other)
    pmag(other)
    assert song.load_song(folder).downbeats[:2] == [0.5, 2.5]


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        ([], "pmag song <file>"),
        (["missing.mp3"], "is not a file"),
        ([CLICKS.parent / "wide.mp4"], "has no sound"),
        (
            ["--kept", "nope"],
            "no song called nope. Fix: choose from none yet (pmag songs), or pmag song <file>",
        ),
    ],
)
def test_mistakes_are_explained(folder, args, problem):
    result = CliRunner().invoke(app, ["song", *map(str, args)])
    assert (result.exit_code, problem in result.stderr) == (1, True)


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        (
            ["song", CLICKS, "--used", "0123456789abcdef"],
            "give only one of a file, --kept, --used or --reference",
        ),
        (["song", "--name", "tune"], "--name goes with a file"),
        (["songs", "set", "clicks"], "say what, with --licence"),
    ],
)
def test_options_that_do_not_go_together_are_refused(folder, args, problem):
    result = CliRunner().invoke(app, list(map(str, args)))
    assert (result.exit_code, f"Invalid value: {problem}" in result.stderr) == (1, True)


def test_only_the_first_hour_of_a_song_is_used(folder, monkeypatch):
    monkeypatch.setattr(song, "LONGEST_SECONDS", 10)
    monkeypatch.setattr(song, "find_beats", lambda samples: ([0.5, 1, 1.5], [0.5]))
    pmag(CLICKS)
    assert song.load_song(folder).duration == 10


def test_a_song_without_beats_is_refused(monkeypatch):
    pytest.importorskip("beat_this")
    nothing = (np.array([]), np.array([]))
    monkeypatch.setattr("pocketmagpie.models.beat_model", lambda: Path("x"))
    monkeypatch.setattr(
        "beat_this.inference.Audio2Beats", lambda path: lambda samples, rate: nothing
    )
    with pytest.raises(song.NoBeats, match="sounds extract <kept song> --from-song"):
        song.find_beats(np.zeros(song.RATE, np.float32))
    with pytest.raises(UserError, match="shorter than a second"):
        song.find_beats(np.zeros(10, np.float32))


def test_shift_moves_bars_by_whole_beats():
    beats = [1, 2, 3, 4, 5, 6]
    assert song.shift(beats, [1.1, 5], 0) == [1, 5]
    assert song.shift(beats, [1, 5], 1) == [2, 6]
    assert song.shift(beats, [1, 5], -1) == [4]
    assert song.shift(beats, [1, 5], 2) == [3]
    pickup = list(range(16))
    assert song.shift(pickup, [3, 7, 11], 2) == [1, 5, 9, 13]
    assert song.shift(pickup, [3, 7, 11], 4) == [3, 7, 11, 15]
    assert song.shift(pickup, [3, 7, 11], -2) == [1, 5, 9, 13]
    assert song.shift(pickup, [3, 7, 11], 0) == [3, 7, 11, 15]
    assert song.shift(pickup, [8], 1) == [1, 5, 9, 13]
    waltz = [2, 5, 8, 11]
    assert song.shift(pickup, waltz, 1) == [0, 3, 6, 9, 12, 15]


def test_bars_cover_the_song_and_are_ranked_by_energy():
    levels = np.repeat([0.1, 0.5, 0.3, 0.2, 0.9, 0.4], song.RATE)
    beats = [0.1, 1, 1.5, 2, 3, 4, 5, 5.9]
    found = song.measure(levels.astype(np.float32), beats, [0.1, 1, 2, 3, 4, 5, 5.9])
    assert [(bar.start, bar.end) for bar in found.bars] == [
        (n, n + 1) for n in range(6)
    ]
    bands = ["low", "high", "mid", "low", "high", "mid"]
    assert [bar.band for bar in found.bars] == bands
    assert found.bars[1].energy == pytest.approx(0.5, abs=0.001)
    silent = np.repeat([0, 0, 0.1, 0.2], song.RATE).astype(np.float32)
    bands = [bar.band for bar in song.measure(silent, [1, 2, 3], [1, 2, 3]).bars]
    assert bands == ["low", "low", "mid", "high"]
    same = song.measure(np.ones(4 * song.RATE, np.float32), [1, 2, 3], [1, 2, 3])
    assert {bar.band for bar in same.bars} == {"mid"}


def test_waveform_keeps_the_loudest_sample_of_each_piece():
    samples = np.zeros(song.RATE + 1, np.float32)
    samples[[0, 9999, -1]] = [0.5, 1.2, -0.75]
    found = song.waveform(samples)
    assert (found.peaks[0], max(found.peaks)) == (0.5, 1)
    assert (found.peaks[-1], len(found.peaks)) == (0.75, 51)


def test_beats_are_read_and_named_between_and_at_the_ends():
    beats = song.Beats([0, 1, 3], 30, 2)
    assert [beats.time(x) for x in (0, 1.25, 1.5, 2)] == [0, 1.5, 2, 3]
    names = [beats.name(t) for t in (0.5, 1.5, 2, 3)]
    assert names == ["0.5b", None, "1.5b", "2b"]
    with pytest.raises(ValueError, match="beats 0b to 2b"):
        beats.time(3)
    with pytest.raises(ValueError, match="the reel has no beats"):
        song.Beats([], 30, 2).time(0)
    ticks = song.Song.model_construct(beats=[0.2, 0.7, 1.5])
    assert song.Beats.counted(ticks, 0.8) == [0.7, 1.5]
    with pytest.raises(ValidationError):
        TypeAdapter(song.Time).validate_python("1b")


def test_a_song_is_kept_once_by_its_sound_with_its_file_name_only(
    folder, counted, tmp_path
):
    first = pmag(CLICKS)
    other = folder.root / "other.flac"
    shutil.copy(CLICKS, other)
    found = pmag(other)
    assert found["kept"]["name"] == "clicks"
    kept = kept_songs()
    assert list(kept) == ["clicks"]
    row = kept["clicks"]
    assert (row["source"], row["cleared"], row["tempo"]) == ("clicks.flac", None, 120)
    assert (row["bands"], row["bars"]) == (first["bands"], first["bars"])
    record = Path.home() / ".pocketmagpie/songs/clicks.json"
    assert "/" not in record.read_text()
    listed = CliRunner().invoke(app, ["songs", "--json"]).stdout
    assert str(Path.home()) not in listed + json.dumps(found)
    assert counted == [1]
    again = tmp_path / "again.flac"
    shutil.copy(CLICKS, again)
    kept_again = CliRunner().invoke(
        app, ["songs", "add", str(again), "--licence", "by"]
    )
    assert "Already kept as clicks" in kept_again.stdout
    assert kept_songs()["clicks"]["licence"] is None


def test_adding_a_song_keeps_it_without_using_it(folder, counted):
    add = ["songs", "add", str(CLICKS), "--name", "tune", "--licence", "own"]
    first = CliRunner().invoke(app, [*add, "--credit", "Me", "--not-cleared", "--json"])
    assert json.loads(first.stdout) == {
        "name": "tune",
        "file": "~/.pocketmagpie/songs/tune.flac",
        "new": True,
        "kept_as": "song",
    }
    row = kept_songs()["tune"]
    assert (row["licence"], row["credit"], row["cleared"]) == ("own", "Me", False)
    assert not (folder.artifacts / "audio/song.flac").exists()
    again = add_or_sound(CLICKS)
    assert (again["name"], again["kept_as"], again["new"]) == ("tune", "song", False)


@pytest.fixture
def no_beats(monkeypatch):
    runs = []

    def find_none(samples):
        runs.append(1)
        raise song.NoBeats("No beats were found.")

    monkeypatch.setattr(song, "find_beats", find_none)
    return runs


def add_or_sound(*args):
    result = CliRunner().invoke(
        app, ["songs", "add", *map(str, args), "--or-sound", "--json"]
    )
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def test_a_track_without_beats_is_kept_once_as_a_sound(
    folder, no_beats, tmp_path, monkeypatch
):
    talk = tone(tmp_path / "a/talk.wav", 300)
    first = add_or_sound(talk)
    assert first == {
        "name": "talk",
        "file": "~/.pocketmagpie/sounds/talk.wav",
        "new": True,
        "kept_as": "sound",
    }
    assert add_or_sound(talk) == first | {"new": False}
    assert no_beats == [1]
    other = tone(tmp_path / "b/talk.wav", 500)
    assert (
        add_or_sound(other, "--cleared", "--licence", "cc0", "--credit", "Me")["name"]
        == "talk_2"
    )
    screen = tmp_path / "Screen.mov"
    video = ["-i", CLICKS.parent / "two_scenes.mp4", "-f", "lavfi", "-i", "sine=d=3"]
    ffmpeg(*video, *("-map", "0:v", "-map", "1:a", "-shortest"), screen)
    assert add_or_sound(screen)["name"] == "screen"
    taken = ["songs", "add", str(tone(tmp_path / "c/new.wav", 700)), "--name", "talk"]
    refused = CliRunner().invoke(app, [*taken, "--or-sound"])
    assert (refused.exit_code, "already used" in refused.stderr) == (1, True)

    rows = {row["name"]: row for row in library.list_sounds()}
    assert sorted(rows) == ["screen", "talk", "talk_2"]
    assert (rows["talk"]["source"], rows["talk"]["cleared"]) == ("added", None)
    assert (rows["talk"]["licence"], rows["talk"]["credit"]) == (None, None)
    other_rights = ("licence", "credit", "cleared")
    assert [rows["talk_2"][key] for key in other_rights] == ["cc0", "Me", True]
    assert rows["talk"]["length"] == pytest.approx(3, abs=0.05)
    assert kept_songs() == {}

    rights = ["--licence", "own", "--credit", "Kai", "--not-cleared"]
    said = CliRunner().invoke(app, ["songs", "add", str(talk), *rights, "--or-sound"])
    assert "rights is saved" in said.output
    add_or_sound(talk)
    row = {row["name"]: row for row in library.list_sounds()}["talk"]
    assert [row[key] for key in other_rights] == ["own", "Kai", False]

    find_same_sound = songs.find_same_sound
    first_look = iter([None])
    monkeypatch.setattr(
        songs,
        "find_same_sound",
        lambda sound_hash: next(first_look, find_same_sound(sound_hash)),
    )
    assert add_or_sound(talk) == first | {"new": False}
    assert len(library.list_sounds()) == 3

    library.sounds.folder.rename(tmp_path / "elsewhere")
    library.sounds.folder.symlink_to(tmp_path / "elsewhere")
    refused = CliRunner().invoke(app, ["songs", "add", str(talk), "--or-sound"])
    assert "is a link" in refused.stderr


def test_a_track_without_beats_is_refused_as_a_song_and_to_an_ai(
    folder, no_beats, tmp_path, monkeypatch
):
    talk = str(tone(tmp_path / "talk.wav"))
    refused = CliRunner().invoke(app, ["songs", "add", talk])
    assert (refused.exit_code, "No beats" in refused.stderr) == (1, True)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    refused = CliRunner().invoke(app, ["songs", "add", talk, "--or-sound"])
    assert (refused.exit_code, "Only the user adds" in refused.stderr) == (1, True)
    assert kept_songs() == {}
    assert library.list_sounds() == []

    monkeypatch.delenv("PMAG_ACTOR")
    monkeypatch.setattr(songs, "LONGEST_SOUND_TRACK_SECONDS", 2)
    refused = CliRunner().invoke(app, ["songs", "add", talk, "--or-sound"])
    assert (refused.exit_code, "fits in a sound" in refused.stderr) == (1, True)
    assert library.list_sounds() == []


def test_the_next_song_does_not_replace_a_kept_one_and_kept_comes_back(
    folder, counted, tmp_path, monkeypatch
):
    pmag(CLICKS)
    pmag(tone(tmp_path / "hum.flac"))
    assert sorted(kept_songs()) == ["clicks", "hum"]
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    found = pmag("--kept", "clicks")
    monkeypatch.delenv("PMAG_ACTOR")
    kept = Path.home() / ".pocketmagpie/songs/clicks.flac"
    copy = folder.artifacts / "audio/song.flac"
    assert copy.read_bytes() == kept.read_bytes()
    assert found["kept"] == {
        "name": "clicks",
        "licence": None,
        "credit": None,
        "cleared": None,
        "from_reference": None,
        "proposed": [],
        "checked": ["silence", "ending stitch"],
        "cut_from": None,
        "cuts": [],
    }
    assert counted == [1, 1]
    shutil.copy(tmp_path / "hum.flac", copy)
    assert pmag()["kept"] is None
    assert counted == [1, 1, 1]


def test_a_default_name_gets_a_number_and_a_chosen_name_that_is_taken_is_refused(
    folder, counted, tmp_path
):
    pmag(tone(tmp_path / "a/song.flac", 300))
    pmag(tone(tmp_path / "b/song.flac", 500))
    assert sorted(kept_songs()) == ["song", "song_2"]
    third = tone(tmp_path / "c/third.flac", 700)
    result = CliRunner().invoke(app, ["song", str(third), "--name", "song"])
    assert (result.exit_code, "already used" in result.stderr) == (1, True)
    assert sorted(kept_songs()) == ["song", "song_2"]
    assert counted == [1, 1]
    assert pmag(tone(tmp_path / "c/+++.flac", 700))["kept"]["name"] == "song_3"


def test_only_a_person_sets_licence_credit_and_cleared(folder, counted, monkeypatch):
    pmag(CLICKS)
    record = Path.home() / ".pocketmagpie/songs/clicks.json"
    before = record.read_bytes()
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    said = CliRunner().invoke(app, ["songs", "set", "clicks", "--cleared"])
    assert (said.exit_code, "Only the user says" in said.stderr) == (1, True)
    assert record.read_bytes() == before
    monkeypatch.delenv("PMAG_ACTOR")
    change = ["songs", "set", "clicks", "--licence", "own", "--credit", "x"]
    assert CliRunner().invoke(app, [*change, "--cleared"]).exit_code == 0
    row = kept_songs()["clicks"]
    assert (row["licence"], row["credit"], row["cleared"]) == ("own", "x", True)
    shown = CliRunner().invoke(app, ["songs"]).stdout
    assert "own" in shown
    assert "not cleared" not in shown


def test_a_song_that_could_not_be_moved_in_leaves_no_record(folder, counted):
    kept = Path.home() / ".pocketmagpie/songs"
    move = os.replace

    def fail_into_songs(source, target):
        if Path(target).parent == kept and Path(target).suffix == ".flac":
            raise OSError("disk full")
        move(source, target)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pocketmagpie.songs.os.replace", fail_into_songs)
        result = CliRunner().invoke(app, ["song", str(CLICKS)])
    assert (result.exit_code, counted) == (1, [1])
    assert not list(kept.iterdir())


def test_a_linked_songs_folder_or_record_is_not_used(folder, counted, tmp_path):
    pmag(CLICKS)
    kept = Path.home() / ".pocketmagpie/songs"
    record = kept / "clicks.json"
    copy = tmp_path / "record.json"
    shutil.copy(record, copy)
    record.unlink()
    record.symlink_to(copy)
    assert kept_songs() == {}
    result = CliRunner().invoke(app, ["song", "--kept", "clicks"])
    assert (result.exit_code, "no record that can be read" in result.stderr) == (
        1,
        True,
    )
    elsewhere = tmp_path / "elsewhere"
    kept.rename(elsewhere)
    kept.symlink_to(elsewhere)
    for args in ([CLICKS], ["--kept", "clicks"]):
        result = CliRunner().invoke(app, ["song", *map(str, args)])
        assert (result.exit_code, "is a link" in result.stderr) == (1, True)
    assert sorted(path.name for path in elsewhere.iterdir()) == [
        "clicks.flac",
        "clicks.json",
    ]
    assert counted == [1]


def test_a_kept_song_replaced_by_a_link_is_refused(folder, counted, tmp_path):
    pmag(CLICKS)
    kept = Path.home() / ".pocketmagpie/songs/clicks.flac"
    copy = tmp_path / "copy.flac"
    shutil.copy(kept, copy)
    kept.unlink()
    kept.symlink_to(copy)
    result = CliRunner().invoke(app, ["song", "--kept", "clicks"])
    assert (result.exit_code, "is a link" in result.stderr) == (1, True)


def held_locks():
    return state._held.__dict__.get("paths", set())


def test_the_slow_analysis_of_a_new_song_runs_before_the_library_lock(
    folder, counted, monkeypatch
):
    seen = []
    facts = songs.song_facts
    monkeypatch.setattr(
        songs,
        "song_facts",
        lambda samples: seen.append(songs.songs.lock in held_locks()) or facts(samples),
    )
    pmag(CLICKS)
    assert seen == [False]


def test_the_beats_of_the_placed_song_are_read_inside_the_song_step(folder, counted):
    pmag(CLICKS)
    seen = []

    def known():
        seen.append(song.song_step(folder).lock in held_locks())

    song.analyse_song(folder, known)
    assert seen == [True]


def test_adding_the_same_song_again_under_the_same_name_says_it_is_kept(
    folder, counted
):
    add = ["songs", "add", str(CLICKS), "--name", "tune"]
    CliRunner().invoke(app, add)
    again = CliRunner().invoke(app, add)
    assert (again.exit_code, "Already kept as tune" in again.stdout) == (0, True)


def test_placing_the_same_song_again_under_the_same_name_places_the_kept_one(
    folder, counted
):
    assert pmag(CLICKS, "--name", "tune")["kept"]["name"] == "tune"
    assert pmag(CLICKS, "--name", "tune")["kept"]["name"] == "tune"
    assert list(kept_songs()) == ["tune"]


def kicks(path, times, seconds):
    rate = 22050
    wave = np.zeros(round(seconds * rate), np.float32)
    since = np.arange(round(0.08 * rate)) / rate
    kick = np.sin(2 * np.pi * 110 * since) * np.exp(-since / 0.02)
    for time in times:
        start = round(time * rate)
        wave[start : start + len(kick)] += 0.8 * kick
    write_wav(path, wave)
    return path


def test_beats_that_sit_late_against_the_hits_are_moved_onto_them(folder, monkeypatch):
    hits = [0.02 + 0.5 * number for number in range(16)]
    late = [round(hit + 0.042, 3) for hit in hits]
    monkeypatch.setattr(song, "find_beats", lambda samples: (late, late[::4]))

    found = pmag(kicks(folder.root / "kicks.wav", hits, 8.5))

    assert found["beats_moved"] == pytest.approx(-0.042, abs=0.01)
    made = song.load_song(folder)
    assert made.beats == pytest.approx(hits, abs=0.01)
    assert made.downbeats == pytest.approx(hits[::4], abs=0.01)
    assert [bar.start for bar in made.bars[1:]] == made.downbeats[1:]


@pytest.mark.parametrize(
    "lags",
    [
        [0.04] * 7 + [0.2] * 9,
        [0.04] * 8 + [0.2] * 25,
        [0.01] * 16,
        [-0.07, -0.02, 0.03, 0.07] * 4,
    ],
    ids=["few beats", "under a quarter", "lag too small", "spread too wide"],
)
def test_beats_stay_where_the_hits_do_not_agree_on_a_lag(lags):
    hits = [float(number) for number in range(len(lags))]
    beats = [hit + lag for hit, lag in zip(hits, lags, strict=True)]
    assert song.lag_of_beats(beats, hits) == 0


def test_a_beat_moved_earlier_never_goes_below_zero():
    assert song.later_by(-0.05, [0.02, 1.0]) == [0, 0.95]


def test_the_beats_of_a_reference_are_moved_onto_its_hits(folder, monkeypatch):
    hits = [0.02 + 0.5 * number for number in range(16)]
    late = [round(hit + 0.042, 3) for hit in hits]
    monkeypatch.setattr(reference, "find_beats", lambda samples: (late, late[::4]))
    track = kicks(folder.root / "kicks.wav", hits, 8.5)

    found = reference.Parts(folder, track).beats()

    assert found == pytest.approx(hits, abs=0.01)


def analysed_before_beats_moved(folder, monkeypatch):
    hits = [0.5 + number / 2 for number in range(16)]
    late = [round(hit + 0.042, 3) for hit in hits]
    monkeypatch.setattr(song, "find_beats", lambda samples: (late, late[::4]))
    file = kicks(folder.root / "kicks.wav", hits, 8.5)
    pmag(file)
    path = folder.artifacts / "beats.json"
    saved = json.loads(path.read_text())
    del saved["audio"]
    path.write_text(json.dumps(saved | {"beats": late, "beats_moved": 0}))
    monkeypatch.setattr("pocketmagpie.cli.last_revision", lambda folder: True)
    return file, hits, late


def fail_to_analyse(monkeypatch, error, *args, at="measure"):
    def fail(*_):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(song, at, fail)
        result = CliRunner().invoke(app, ["song", *map(str, args)])
    assert result.exit_code != 0


@pytest.mark.parametrize(
    "error", [RuntimeError, KeyboardInterrupt], ids=["failed", "stopped"]
)
def test_a_reanalysis_that_does_not_finish_keeps_where_the_beats_are(
    folder, monkeypatch, error
):
    file, _, late = analysed_before_beats_moved(folder, monkeypatch)

    fail_to_analyse(monkeypatch, error, "--downbeat-offset", "1")
    fail_to_analyse(monkeypatch, error, "--downbeat-offset", "1")
    plain = pmag()

    assert plain["beats_moved"] == 0
    assert song.load_song(folder).beats == late
    fail_to_analyse(monkeypatch, error)
    [warning] = pmag(file)["warnings"]
    assert "The beats moved by -42 ms" in warning


def test_a_failed_analysis_of_another_song_does_not_pass_on_the_old_beats(
    folder, monkeypatch
):
    _, hits, _ = analysed_before_beats_moved(folder, monkeypatch)
    other = kicks(folder.root / "other.wav", hits, 9)

    fail_to_analyse(monkeypatch, RuntimeError, other, at="decode_song")

    assert pmag()["beats_moved"] == pytest.approx(-0.042, abs=0.01)
