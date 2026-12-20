import json
import tempfile
import wave
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import song
from pocketmagpie.cli import app
from pocketmagpie.scan import scan
from pocketmagpie.song_cuts import frame_loudness, silence_at_the_ends
from pocketmagpie.songs import describe_song
from pocketmagpie.sound import timeline
from pocketmagpie.sound.timeline import Window
from pocketmagpie.state import UserError, config, config_path, open_folder
from pocketmagpie.tools import run_tool

SILENCE_FIRST = 1.0
CLICKS_SECONDS = 10
BREAK_SECONDS = 0.3
TAIL_SECONDS = 3
LAST_CLICK_END = 9.65
STITCH_START = SILENCE_FIRST + LAST_CLICK_END


def burst(frequency, seconds):
    at = np.arange(int(seconds * song.RATE)) / song.RATE
    return np.sin(2 * np.pi * frequency * at) * np.exp(-at * 60) * 0.8


def write_wav(path, parts):
    samples = np.concatenate(parts)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(song.RATE)
        out.writeframes((samples * 32767).astype(np.int16).tobytes())
    return path


def quiet(seconds):
    return np.zeros(int(seconds * song.RATE))


def clicks(seconds):
    track = np.zeros(int(seconds * song.RATE))
    for at in np.arange(0.1, seconds - 0.2, 0.5):
        click = burst(1000, 0.05)
        track[int(at * song.RATE) : int(at * song.RATE) + len(click)] += click
    return track


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    opened = open_folder(tmp_path / "Trip")
    scan(opened)
    return opened


@pytest.fixture
def stitched(tmp_path):
    tail = (
        np.sin(2 * np.pi * 2000 * np.arange(TAIL_SECONDS * song.RATE) / song.RATE) * 0.5
    )
    parts = [
        quiet(SILENCE_FIRST),
        clicks(CLICKS_SECONDS),
        quiet(BREAK_SECONDS),
        tail,
    ]
    return write_wav(tmp_path / "x.wav", parts)


@pytest.fixture
def beats(monkeypatch):
    runs = []

    def find(samples):
        runs.append(len(samples) / song.RATE)
        loud = np.flatnonzero(np.abs(samples) > 0.6) / song.RATE
        found = [float(t) for t in loud[np.diff(loud, prepend=-1) > 0.2]]
        return found, found[::4]

    monkeypatch.setattr(song, "find_beats", find)
    return runs


def pmag(*args, ok=True):
    result = CliRunner().invoke(app, ["song", *map(str, args), "--json"])
    assert (result.exit_code == 0) == ok, result.stderr
    return json.loads(result.stdout) if ok else result.output


def length(path):
    shown = run_tool(
        "ffprobe", "-show_entries", "format=duration", "-of", "csv=p=0", path
    )
    return float(shown)


def test_a_silent_start_and_a_stitched_tail_are_proposed(folder, stitched, beats):
    proposed = pmag(stitched)["kept"]["proposed"]
    reasons = [cut["reason"] for cut in proposed]
    assert reasons[0] == "silence at the start"
    assert proposed[0]["start"] == 0
    assert reasons[1].startswith("ending stitch")
    assert proposed[1]["start"] == pytest.approx(STITCH_START, abs=0.15)
    assert proposed[1]["end"] == pytest.approx(14.3, abs=0.1)


def test_plain_clicks_get_no_proposal(folder, tmp_path, beats):
    plain = write_wav(tmp_path / "plain.wav", [clicks(CLICKS_SECONDS)])
    kept = pmag(plain)["kept"]
    assert kept["proposed"] == []


class Talker:
    name = "talker"
    version = "1"

    def check_ready(self):
        pass

    def classify(self, wav):
        return [
            Window(0, 4, {"music": 0.9}),
            Window(4, 7, {"speech": 0.9}),
            Window(7, 14, {"music": 0.9}),
        ]


def test_talking_over_no_music_is_proposed_when_the_classifier_is_ready(
    folder, tmp_path, beats, monkeypatch
):
    monkeypatch.setitem(timeline.CLASSIFIERS, "talker", Talker)
    config().model_copy(update={"sound_classifier": "talker"}).save(config_path())
    plain = write_wav(tmp_path / "plain.wav", [clicks(CLICKS_SECONDS)])
    kept = pmag(plain)["kept"]
    assert kept["proposed"] == [{"start": 4, "end": 7, "reason": "talking"}]
    assert kept["checked"] == ["silence", "ending stitch", "talking"]


def test_talking_is_checked_when_the_temporary_folder_is_behind_a_link(
    folder, tmp_path, beats, monkeypatch
):
    real = tmp_path / "private-tmp"
    real.mkdir()
    (tmp_path / "tmp").symlink_to(real)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    monkeypatch.setitem(timeline.CLASSIFIERS, "talker", Talker)
    config().model_copy(update={"sound_classifier": "talker"}).save(config_path())
    plain = write_wav(tmp_path / "plain.wav", [clicks(CLICKS_SECONDS)])
    assert "talking" in pmag(plain)["kept"]["checked"]


def test_a_cut_makes_a_new_kept_song_and_leaves_the_others_alone(
    folder, stitched, beats, tmp_path
):
    kept = pmag(stitched, "--name", "x")["kept"]
    parent = Path.home() / ".pocketmagpie/songs/x.flac"
    before = (stitched.read_bytes(), parent.read_bytes())
    stitch = kept["proposed"][1]
    made = pmag("--cut", f"{stitch['start']}-{stitch['end']}")["kept"]
    assert made["name"] == "x_cut"
    assert made["cut_from"] == "x"
    assert made["cuts"] == [{**stitch, "reason": "asked"}]
    cut_copy = Path.home() / ".pocketmagpie/songs/x_cut.flac"
    assert length(cut_copy) == pytest.approx(
        length(parent) - (stitch["end"] - stitch["start"]), abs=0.1
    )
    assert (stitched.read_bytes(), parent.read_bytes()) == before
    assert beats[-1] == pytest.approx(length(cut_copy), abs=0.1)
    assert made["proposed"] == []
    assert made["checked"] == []


def test_the_same_cut_again_reuses_the_copy_even_with_its_name(folder, stitched, beats):
    pmag(stitched, "--name", "x")
    first = pmag("--cut", "10.65-14.3", "--name", "short")["kept"]
    again = pmag("--kept", "x", "--cut", "10.65-14.3", "--name", "short")["kept"]
    assert (first["name"], again["name"]) == ("short", "short")
    assert not (Path.home() / ".pocketmagpie/songs/short_2.flac").exists()


def test_a_second_cut_adds_to_the_first_in_the_full_songs_times(
    folder, stitched, beats
):
    pmag(stitched, "--name", "x")
    pmag("--cut", "0-1", "--name", "step")
    second = pmag("--cut", "10.65-14.3")["kept"]
    assert second["cut_from"] == "x"
    assert [(c["start"], c["end"]) for c in second["cuts"]] == [(0, 1), (10.65, 14.3)]


def test_a_tiny_cut_removes_exactly_its_samples(folder, stitched, beats):
    pmag(stitched, "--name", "x")
    parent = Path.home() / ".pocketmagpie/songs/x.flac"
    made = pmag("--cut", "5.001-5.011")["kept"]
    cut_copy = Path.home() / ".pocketmagpie/songs/x_cut.flac"
    assert made["name"] == "x_cut"
    assert length(parent) - length(cut_copy) == pytest.approx(0.01, abs=0.002)


def test_a_failing_classifier_does_not_stop_a_song_being_kept(
    folder, tmp_path, beats, monkeypatch
):
    class Broken(Talker):
        def classify(self, wav):
            raise UserError("The classifier failed. Fix: run it again")

    monkeypatch.setitem(timeline.CLASSIFIERS, "broken", Broken)
    config().model_copy(update={"sound_classifier": "broken"}).save(config_path())
    plain = write_wav(tmp_path / "plain.wav", [clicks(CLICKS_SECONDS)])
    assert pmag(plain)["kept"]["checked"] == ["silence", "ending stitch"]


def test_silence_late_in_a_long_song_starts_where_it_starts():
    seconds = 300
    noise = np.random.default_rng(0).uniform(-0.5, 0.5, seconds * song.RATE)
    samples = np.concatenate([noise, np.zeros(2 * song.RATE)]).astype(np.float32)
    ended = silence_at_the_ends(frame_loudness(samples), seconds + 2)
    assert ended[0].start == pytest.approx(seconds, abs=0.05)


def test_trailing_silence_does_not_count_toward_the_stitch(tmp_path, folder, beats):
    tail = np.sin(2 * np.pi * 2000 * np.arange(7 * song.RATE) / song.RATE) * 0.5
    parts = [clicks(CLICKS_SECONDS), quiet(BREAK_SECONDS), tail, quiet(4)]
    reasons = [
        c["reason"]
        for c in pmag(write_wav(tmp_path / "s.wav", parts))["kept"]["proposed"]
    ]
    assert any(reason.startswith("ending stitch") for reason in reasons)


def test_keep_makes_a_cut_of_what_is_left(folder, stitched, beats):
    pmag(stitched, "--name", "x")
    made = pmag("--keep", "1-11")["kept"]
    assert [(cut["start"], cut["end"]) for cut in made["cuts"]] == [(0, 1), (11, 14.3)]
    assert length(Path.home() / ".pocketmagpie/songs/x_cut.flac") == pytest.approx(
        10, abs=0.1
    )


@pytest.mark.parametrize(
    ("options", "said"),
    [
        (["--cut", "five"], "START-END"),
        (["--cut", "5-3"], "before its end"),
        (["--cut", "5-99"], "outside"),
        (["--keep", "0-14.3"], "nothing to cut"),
        (["--keep", "2-2.5"], "shorter than a second"),
    ],
)
def test_a_cut_that_cannot_be_made_is_refused(folder, stitched, beats, options, said):
    pmag(stitched, "--name", "x")
    assert said in pmag(*options, ok=False)
    assert not (Path.home() / ".pocketmagpie/songs/x_cut.flac").exists()
    made = pmag("--cut", "3.001-3.004", "--cut", "5-6")["kept"]
    assert [(c["start"], c["end"]) for c in made["cuts"]] == [(5, 6)]


def test_a_cut_needs_a_song_in_the_project(folder):
    assert "pmag song <file>" in pmag("--cut", "1-2", ok=False)


def test_a_cut_past_the_end_of_an_odd_length_song_is_refused(folder, tmp_path, beats):
    odd = write_wav(tmp_path / "odd.wav", [clicks(10), quiet(0.3004)])
    pmag(odd, "--name", "x")
    assert "nothing to cut" in pmag("--cut", "10.3-10.305", ok=False)
    assert not (Path.home() / ".pocketmagpie/songs/x_cut.flac").exists()


def renamed_full_song(tmp_path):
    songs = Path.home() / ".pocketmagpie/songs"
    pmag(write_wav(tmp_path / "a.wav", [quiet(1), clicks(10)]), "--name", "x")
    pmag("--cut", "0-1")
    for suffix in (".flac", ".json"):
        (songs / f"x{suffix}").rename(songs / f"y{suffix}")
    pmag(write_wav(tmp_path / "b.wav", [clicks(6), quiet(2), clicks(6)]), "--name", "x")
    pmag("--kept", "x_cut")
    return songs


def test_a_cut_copy_finds_its_full_song_by_sound_after_a_rename(
    folder, tmp_path, beats
):
    renamed_full_song(tmp_path)
    assert pmag("--cut", "3-4")["kept"]["cut_from"] == "y"


def test_a_cut_copy_whose_full_song_is_gone_is_refused(folder, tmp_path, beats):
    songs = renamed_full_song(tmp_path)
    (songs / "y.flac").unlink()
    (songs / "y.json").unlink()
    assert "is gone" in pmag("--cut", "5-6", ok=False)


def test_a_cut_to_the_end_of_an_odd_length_song_leaves_none_of_its_tail(
    folder, tmp_path, beats
):
    odd = write_wav(tmp_path / "odd.wav", [clicks(10), quiet(0.3046)])
    pmag(odd, "--name", "x")
    pmag("--keep", "0-9")
    copy = Path.home() / ".pocketmagpie/songs/x_cut.flac"
    assert length(copy) == pytest.approx(9, abs=0.001)


def test_a_copy_of_a_copy_keeps_what_was_set_on_the_first_copy(folder, tmp_path, beats):
    pmag(write_wav(tmp_path / "a.wav", [quiet(1), clicks(10)]), "--name", "x")
    pmag("--cut", "0-1")
    describe_song("x_cut", ["calm"], "edited copy", clear_tags=False)
    made = pmag("--cut", "9-10")["kept"]
    saved = json.loads(
        (Path.home() / f".pocketmagpie/songs/{made['name']}.json").read_text()
    )
    assert (saved["tags"], saved["description"]) == (["calm"], "edited copy")


def test_a_cut_inside_earlier_cuts_changes_nothing(folder, stitched, beats):
    pmag(stitched, "--name", "x")
    pmag("--cut", "10.65-14.3")
    assert "Nothing changed" in pmag("--cut", "11-12", ok=False)


def test_a_bad_classifier_setting_does_not_stop_a_song_being_kept(
    folder, tmp_path, beats
):
    config().model_copy(update={"sound_classifier": "nope"}).save(config_path())
    plain = write_wav(tmp_path / "plain.wav", [clicks(CLICKS_SECONDS)])
    assert pmag(plain)["kept"]["checked"] == ["silence", "ending stitch"]
