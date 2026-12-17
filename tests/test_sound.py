import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from test_render import build, cut, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import pipeline, sound
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.outings import load_outings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_step
from pocketmagpie.state import UserError, fingerprint, open_folder
from pocketmagpie.tools import run_tool

RATE = 8000


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 640)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        folder = open_folder(made)
        [outing] = pipeline.load_outings(folder).outings
        make_proxies(folder, outing)
    return made


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def folder(tmp_path, home, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    return folder


def tone(path, seconds=0.2, frequency=440):
    ffmpeg("-y", "-f", "lavfi", "-i", f"sine=f={frequency}:d={seconds}", path)
    return path


def levels(video: str) -> dict[str, float]:
    raw = run_tool(
        "ffmpeg", "-i", Path(video), "-ac", "1", "-ar", str(RATE), "-f", "f32le"
    )
    samples = np.frombuffer(raw, np.float32)

    def window(start, end):
        return float(
            np.sqrt(np.mean(samples[int(start * RATE) : int(end * RATE)] ** 2))
        )

    return {
        "before": window(0.02, 0.15),
        "effect": window(0.22, 0.38),
        "between": window(0.43, 0.48),
        "clip": window(0.55, 1.05),
    }


def quiet_song(folder):
    song = folder.state / "outings/day/audio/song.flac"
    ffmpeg("-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "3", song)


def test_a_clip_and_a_sound_effect_are_heard_only_at_their_time(
    folder, home, monkeypatch, tmp_path
):
    plan = {
        "clips": [
            {"clip": "c001", "in": 1, "until": 0.5},
            {"clip": "c002", "in": 0.5, "until": 1.1, "sound": 0},
        ],
        "sounds": [
            {"sound": "blip", "at": 0.2},
            {"sound": "blip", "at": 5},
        ],
    }
    build(folder, monkeypatch)
    quiet_song(folder)
    assert CliRunner().invoke(app, ["sounds", "add", str(tone(tmp_path / "blip.wav"))])

    refused = CliRunner().invoke(
        app,
        ["build", "day", json.dumps(plan | {"sounds": [{"sound": "nope", "at": 1}]})],
    )
    assert "There is no sound called nope" in refused.stderr

    assert pmag("build", json.dumps(plan))["sounds"] == 2
    drafted = pmag("render", "--draft")
    assert (
        "Sound 2, blip is left out: it starts after the reel ends"
        in drafted["warnings"][0]
    )
    heard = levels(drafted["files"][0])
    assert heard["before"] < 0.002
    assert heard["between"] < 0.002
    assert heard["effect"] > 0.03
    assert heard["clip"] > 0.03
    final = levels(pmag("render", "--final")["files"][0])
    assert final["before"] < 0.002
    assert final["effect"] > 0.03
    assert final["clip"] > 0.03

    plan["clips"][1]["sound"] = -20
    del plan["sounds"]
    pmag("build", json.dumps(plan))
    quieter = levels(pmag("render", "--draft")["files"][0])
    assert quieter["clip"] == pytest.approx(heard["clip"] / 10, rel=0.15)
    assert quieter["effect"] == pytest.approx(heard["effect"], rel=0.15)

    pmag("build", json.dumps(plan | {"sounds": []}))
    gone = levels(pmag("render", "--draft")["files"][0])
    assert gone["effect"] < 0.002


def test_a_sound_is_cut_at_the_end_of_the_reel_and_left_out_after_it(home, tmp_path):
    path = tone(tmp_path / "long.wav", seconds=2)
    sound.add_sound(path, "long")
    warnings = []
    uses = [sound.Placed(sound="long", at=at) for at in (1, 2.5, 3)]
    voices = sound.effect_voices(uses, 3, warnings)
    assert len(voices.chains) == 2
    assert [text.removesuffix(".") for text in warnings] == [
        "Sound 2, long is cut short at 3.00 s",
        "Sound 3, long is left out: it starts after the reel ends",
    ]


def test_a_cut_without_sound_has_the_fingerprint_it_had_before(folder, monkeypatch):
    build(folder, monkeypatch)
    [outing] = load_outings(folder).outings
    found = load_revision(folder, outing)
    assert "sounds" not in found.fingerprinted()
    assert all("sound" not in clip for clip in found.fingerprinted()["clips"])
    assert not [
        key
        for key in render_step(folder, outing, final=True).inputs()
        if key.startswith("sounds/")
    ]
    found.clips[0].sound = -6
    assert found.fingerprinted()["clips"][0]["sound"] == -6
    assert fingerprint(found.fingerprinted()) != fingerprint(
        load_revision(folder, outing).fingerprinted()
    )


def test_a_sound_is_added_only_when_ffmpeg_reads_it_as_sound(home, tmp_path):
    def add(path, *options):
        return CliRunner().invoke(app, ["sounds", "add", str(path), *options, "--json"])

    text = tmp_path / "words.wav"
    text.write_text("not audio")
    assert "can't be read as sound" in add(text).stderr
    video = tmp_path / "silent.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=d=0.2", video)
    assert add(video).exit_code != 0
    good = tone(tmp_path / "Good Hit.wav")
    assert "not allowed" in add(good, "--name", "Bad-Name").stderr

    made = json.loads(add(good).stdout)
    assert made["name"] == "good_hit"
    assert (home / ".pocketmagpie/sounds/good_hit.wav").exists()
    assert (
        "already used" in add(tone(tmp_path / "other.wav"), "--name", "good_hit").stderr
    )
    listed = json.loads(CliRunner().invoke(app, ["sounds", "--json"]).stdout)
    [row] = listed["sounds"]
    assert (row["name"], row["length"]) == ("good_hit", pytest.approx(0.2, abs=0.02))
    with pytest.raises(UserError, match="no sound called x"):
        sound.check_sound("x")
