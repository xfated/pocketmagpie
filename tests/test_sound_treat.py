import shutil

import numpy as np
import pytest
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.library import hash_of
from pocketmagpie.sound import Spoken
from pocketmagpie.sound.library import SoundRecord, read_record, sounds, store_sound
from pocketmagpie.tools import run_tool

RATE = 48000
DRY_UNTIL = round(0.012 * RATE)
PEAK_LIMIT = 10 ** (-1 / 20)


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


@pytest.fixture
def add(tmp_path):
    def add(source, record=None, rate=RATE):
        path = tmp_path / "source.wav"
        ffmpeg("-f", "lavfi", "-i", source, "-ar", str(rate), path)
        store_sound("dry", record or SoundRecord(), lambda to: shutil.copy(path, to))

    return add


def tone(hertz, level=0.25, seconds=1.0):
    return f"aevalsrc='{level}*sin(2*PI*{hertz}*t)':s={RATE}:d={seconds}"


def samples(name):
    raw = run_tool("ffmpeg", "-i", sounds.check(name), "-f", "f32le")
    return np.frombuffer(raw, "<f4").astype(float)


def treat(*options, name="wet"):
    pmag("sounds", "treat", "dry", "--name", name, *options)
    return samples(name)


def refused(*options, name="wet"):
    command = ["sounds", "treat", "dry", "--name", name, *options]
    result = CliRunner().invoke(app, command)
    assert result.exit_code != 0
    return result.stderr


def decibels(part):
    return 20 * np.log10(np.sqrt(np.mean(part**2)))


@pytest.mark.parametrize(
    ("option", "hertz"), [(("--low-cut", "800"), 100), (("--high-cut", "1500"), 8000)]
)
def test_a_cut_lowers_a_tone_past_it(add, option, hertz):
    add(tone(hertz))
    middle = slice(RATE // 4, 3 * RATE // 4)
    assert decibels(treat(*option)[middle]) < decibels(samples("dry")[middle]) - 20


def test_the_room_adds_a_tail_that_fades_60_dB_over_its_seconds(add):
    add(f"aevalsrc='0.25*lt(t,0.002)':s={RATE}:d=0.01")
    wet = treat("--room", "1", "--room-seconds", "1")
    assert len(wet) / RATE == pytest.approx(1.01, abs=0.01)
    early, late = (wet[round(at * RATE) :][: RATE // 5] for at in (0.1, 0.6))
    assert decibels(early) - decibels(late) == pytest.approx(30, abs=3)


def test_the_room_leaves_the_dry_sound_unchanged_before_it_starts(add):
    add(tone(1000, seconds=0.5))
    wet, dry = treat("--room", "0.5"), samples("dry")
    assert wet[:DRY_UNTIL] == pytest.approx(dry[:DRY_UNTIL], abs=1e-6)
    assert not np.allclose(wet[: len(dry)], dry, atol=1e-3)


def test_a_loud_sound_is_turned_down_and_never_clipped(add):
    add(tone(1000, level=0.99, seconds=2))
    wet = treat("--low-cut", "180", "--room", "1")
    assert np.abs(wet).max() <= PEAK_LIMIT + 1e-6
    steady = wet[RATE : 2 * RATE]
    power = np.abs(np.fft.rfft(steady * np.blackman(len(steady)))) ** 2
    hertz = np.fft.rfftfreq(len(steady), 1 / RATE)
    elsewhere = power[np.abs(hertz - 1000) > 50]
    assert 10 * np.log10(elsewhere.max() / power.max()) < -90


def test_what_is_known_of_a_sound_carries_over_and_the_original_stays(add):
    known = SoundRecord(
        source="extracted",
        licence="CC0",
        credit="Sound: A",
        cleared=False,
        role="voice",
        url="https://example.com/a",
        clip="ref1",
        song="memo",
        peak=0.5,
        lines=[Spoken(start=0, end=1, text="Next stop.")],
    )
    add(tone(1000), known)
    before = hash_of(sounds.check("dry"))
    treat("--room", "0.2")
    assert read_record(sounds.check("wet")) == known.model_copy(update={"peak": None})
    assert hash_of(sounds.check("dry")) == before
    assert read_record(sounds.check("dry")) == known


@pytest.mark.parametrize("options", [(), ("--room", "0"), ("--room-seconds", "1")])
def test_a_treatment_that_changes_nothing_is_refused(add, options):
    add(tone(1000))
    assert "Fix:" in refused(*options)
    assert sounds.path("wet") is None


@pytest.mark.parametrize(
    "options",
    [
        ("--room", "1.5"),
        ("--room", "0.3", "--room-seconds", "5"),
        ("--low-cut", "10"),
        ("--low-cut", "1500", "--high-cut", "1200"),
    ],
)
def test_a_treatment_out_of_range_is_refused(add, options):
    add(tone(1000))
    refused(*options)
    assert sounds.path("wet") is None


def test_a_taken_name_is_refused(add):
    add(tone(1000))
    assert "already used" in refused("--room", "0.3", name="dry")


def test_a_sound_over_5_minutes_is_refused(add):
    add("anullsrc=r=4000:d=301", rate=4000)
    assert "5 minutes" in refused("--room", "0.3")


def test_a_recording_with_volume_tags_is_treated(tmp_path):
    path = tmp_path / "tagged.mp3"
    tags = ["REPLAYGAIN_TRACK_GAIN=-3 dB", "REPLAYGAIN_TRACK_PEAK=0.9"]
    metadata = [part for tag in tags for part in ("-metadata", tag)]
    plain = tmp_path / "plain.mp3"
    ffmpeg("-f", "lavfi", "-i", tone(440), plain)
    ffmpeg("-i", plain, *metadata, "-c", "copy", path)
    pmag("sounds", "add", path, "--name", "dry")
    assert len(treat("--room", "0.3"))
