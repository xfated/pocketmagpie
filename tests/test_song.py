import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import torch
from pydantic import TypeAdapter, ValidationError
from typer.testing import CliRunner

from pocketmagpie import pipeline, song
from pocketmagpie.cli import app
from pocketmagpie.outings import Outing, Outings, OutingSettings, SongSettings
from pocketmagpie.song import Waveform
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import find_tool, run_tool

CLICKS = Path(__file__).parent / "synthetic/clicks.flac"
WEIGHTS = Path(torch.hub.get_dir(), "checkpoints/beat_this-final0.ckpt")


@pytest.fixture
def folder(tmp_path, monkeypatch):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    pipeline.scan(folder)
    outing = Outing(id="day", label="", date="2027-03-04", files=[])
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    return folder


def pmag(*args):
    result = CliRunner().invoke(app, ["song", "day", *map(str, args), "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


@pytest.mark.skipif(not WEIGHTS.exists(), reason="needs: pmag models fetch")
def test_beats_and_bars_of_the_generated_song():
    raw = run_tool("ffmpeg", "-i", CLICKS, "-ar", str(song.RATE), "-f", "f32le")
    beats, downbeats = song.find_beats(np.frombuffer(raw, np.float32))
    assert beats == pytest.approx(np.arange(0.25, 16.3, 0.5), abs=0.04)
    assert downbeats == pytest.approx(np.arange(0.25, 16.3, 2), abs=0.04)


def test_a_song_from_a_video(folder, monkeypatch, tmp_path):
    # The second track is the default one, and the file says where it was shot.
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

    copy = folder.state / "outings/day/audio/song.flac"
    assert b"Home" not in copy.read_bytes()
    raw = run_tool("ffmpeg", "-i", copy, "-ac", "1", "-f", "f32le")
    spectrum = np.abs(np.fft.rfft(np.frombuffer(raw, np.float32)[:48000]))  # 1 s
    # As loud as the source, although that is mono.
    loudest = Waveform.load(folder.state / "outings/day/waveform.json").peaks[50]
    assert loudest == pytest.approx(0.125, abs=0.01)
    assert spectrum.argmax() == pytest.approx(900, abs=1)

    assert pipeline.status(folder).outings["day"]["song"].status == "ready"
    copy.write_bytes(CLICKS.read_bytes())
    step = pipeline.status(folder).outings["day"]["song"]
    assert (step.status, step.reason) == ("stale", "changed: audio/song.flac")


def test_the_downbeat_offset_is_kept_for_the_next_song(folder, monkeypatch):
    grid = [n / 2 for n in range(32)]
    monkeypatch.setattr(song, "find_beats", lambda samples: (grid, grid[::4]))
    pmag(CLICKS)
    outing = pipeline.load_outings(folder).outings[0]
    assert song.load_song(folder, outing).downbeats[:2] == [0, 2]
    settings = OutingSettings(song=SongSettings(downbeat_offset=2))
    settings.save(folder.state / "outings/day/outing.json")
    step = pipeline.status(folder).outings["day"]["song"]
    assert (step.status, step.reason) == ("stale", "changed: song.downbeat_offset")
    pmag("--downbeat-offset", "1")
    assert song.load_song(folder, outing).downbeats[:2] == [0.5, 2.5]
    other = folder.root / "other.flac"
    shutil.copy(CLICKS, other)
    pmag(other)
    assert song.load_song(folder, outing).downbeats[:2] == [0.5, 2.5]


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        ([], "pmag song day <file>"),
        (["missing.mp3"], "is not a file"),
        ([CLICKS.parent / "wide.mp4"], "has no sound"),
    ],
)
def test_mistakes_are_explained(folder, args, problem):
    result = CliRunner().invoke(app, ["song", "day", *map(str, args)])
    assert (result.exit_code, problem in result.stderr) == (1, True)


def test_only_the_first_hour_of_a_song_is_used(folder, monkeypatch):
    monkeypatch.setattr(song, "LONGEST", 10)
    monkeypatch.setattr(song, "find_beats", lambda samples: ([0.5, 1, 1.5], [0.5]))
    pmag(CLICKS)
    outing = pipeline.load_outings(folder).outings[0]
    assert song.load_song(folder, outing).duration == 10


def test_a_song_without_beats_is_refused(monkeypatch):
    pytest.importorskip("beat_this")
    nothing = (np.array([]), np.array([]))
    monkeypatch.setattr("pocketmagpie.models.beat_model", lambda: Path("x"))
    monkeypatch.setattr(
        "beat_this.inference.Audio2Beats", lambda path: lambda samples, rate: nothing
    )
    with pytest.raises(UserError, match="No beats"):
        song.find_beats(np.zeros(song.RATE, np.float32))
    with pytest.raises(UserError, match="shorter than a second"):
        song.find_beats(np.zeros(10, np.float32))


def test_shift_moves_bars_by_whole_beats():
    beats = [1, 2, 3, 4, 5, 6]
    assert song.shift(beats, [1.1, 5], 0) == [1, 5]
    assert song.shift(beats, [1, 5], 1) == [2, 6]
    assert song.shift(beats, [1, 5], -1) == [4]
    assert song.shift(beats, [1, 5], 2) == [3]
    pickup = list(range(16))  # Three beats before the first whole bar.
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
    beats = song.Beats([0, 1, 3], 30)
    assert [beats.time(x) for x in (0, 1.25, 1.5, 2)] == [0, 1.5, 2, 3]
    names = [beats.name(t) for t in (0.5, 1.5, 2, 3)]
    assert names == ["0.5b", None, "1.5b", "2b"]
    with pytest.raises(ValueError, match="beats 0b to 2b"):
        beats.time(3)
    with pytest.raises(ValueError, match="the reel has no beats"):
        song.Beats([], 30).time(0)
    ticks = song.Song.model_construct(beats=[0.2, 0.7, 1.5])
    assert song.Beats.counted(ticks, 0.8) == [0.7, 1.5]  # 0.1 s before still counts
    with pytest.raises(ValidationError):  # A beat needs the beats to be read.
        TypeAdapter(song.Time).validate_python("1b")
