import json
import shutil

import numpy as np
import pytest
from helpers import ffmpeg, pmag, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.colour import Grade, grade, matching_grade
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder

BOX = {"x": 0.5, "y": 0.5, "width": 0.4, "height": 0.4}


def speckles():
    return np.random.default_rng(3).uniform(0.05, 0.9, (90, 160, 3))


@pytest.mark.parametrize(
    "light",
    [
        {"exposure": -1.25},
        {"exposure": 1.5, "contrast": -0.5},
        {"warmth": 0.75, "tint": -0.5},
    ],
    ids=["dim", "fog", "warm"],
)
def test_the_grade_brings_a_picture_to_another_light(light):
    goal = grade(speckles(), Grade(**light))
    found = matching_grade([speckles()], [goal])
    left = np.abs(grade(speckles(), found) - goal).mean()
    assert left < 0.2 * np.abs(speckles() - goal).mean()


def test_the_same_light_needs_no_grade():
    assert matching_grade([speckles()], [speckles()]) == Grade()


def test_a_match_leaves_saturation_alone():
    dull = grade(speckles(), Grade(saturation=-0.8))
    assert matching_grade([speckles()], [dull]).saturation == 0


@pytest.fixture(scope="module")
def scenes(shared_template):
    def build(made):
        for name, level in (("a", 0.6), ("b", 0.25), ("c", 0.85)):
            grey = (
                f"color=c=gray:s=320x180:r=30:d=4,geq=lum='255*{level}*(0.7+0.3*X/W)'"
            )
            grey += ":cb=128:cr=128,format=yuv420p"
            ffmpeg("-f", "lavfi", "-i", grey, "-crf", 8, made / f"{name}.mp4")
        folder = open_folder(made)
        scan(folder)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda _: ([1], [1]))
            song_and_lengths(folder)

    return shared_template("scene_light", build)


@pytest.fixture
def folder(tmp_path, scenes, monkeypatch):
    shutil.copytree(scenes, tmp_path / "scenes")
    monkeypatch.chdir(tmp_path / "scenes")
    open_folder(tmp_path / "scenes")


def lay(shot=None, **inset):
    shots = [
        {"clip": "c002", "in": 0, "until": 2} | (shot or {}),
        {"clip": "c003", "in": 0, "until": 4},
    ]
    laid = {"clip": "c001", "in": 1, "from": 0.5, "to": 1.5, "box": BOX} | inset
    pmag("build", json.dumps({"clips": shots, "insets": [laid]}))


def test_the_measured_grade_puts_the_inset_in_the_light_of_its_shot(folder):
    lay()
    found = pmag("scene-light", 1)
    assert (found["inset"], found["clip"], found["over"]) == (1, "c001", [1])
    assert found["scene"]["light"] < found["filmed"]["light"] - 0.2
    assert found["grade"]["exposure"] < -0.5


def test_an_inset_over_a_cut_is_measured_against_both_shots(folder):
    lay(**{"from": 1, "to": 3})
    assert pmag("scene-light", 1)["over"] == [1, 2]


def test_the_grade_of_the_shot_counts_and_that_of_the_inset_does_not(folder):
    lay()
    before = pmag("scene-light", 1)
    lay({"grade": {"exposure": -1}}, grade={"exposure": 1})
    after = pmag("scene-light", 1)
    assert after["filmed"] == before["filmed"]
    assert after["scene"]["light"] < before["scene"]["light"] - 0.03


@pytest.mark.parametrize("held", [{"freeze": True}, {"reverse": True}])
def test_a_held_or_reversed_inset_is_measured(folder, held):
    lay(**held)
    assert pmag("scene-light", 1)["over"] == [1]


def test_an_unknown_inset_is_refused_with_a_fix(folder):
    lay()
    refused = CliRunner().invoke(app, ["scene-light", "2"])
    assert refused.exit_code and "There is no inset 2" in refused.output
