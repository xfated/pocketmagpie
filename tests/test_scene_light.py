import json
import shutil
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import ffmpeg, pmag, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.colour import Grade, grade, matching_grade
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.shot_object import Shot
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
        for name, level in (
            ("a", "0.6"),
            ("b", "0.25"),
            ("c", "0.85"),
            ("d", "(0.2+0.15*T)"),
        ):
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


@pytest.mark.parametrize("goal", [(0.02, 0.2), (0.8, 0.95)], ids=["night", "snow"])
@pytest.mark.parametrize("noise", [0, 0.2])
def test_grey_stays_grey_also_when_the_other_light_is_out_of_reach(goal, noise):
    coloured = np.random.default_rng(1).normal(0, noise, (3000, 3))
    mine = np.linspace(0.3, 0.9, 3000)[:, None] + coloured
    found = matching_grade([mine], [np.linspace(*goal, 3000)[:, None] * np.ones(3)])
    seen = grade(np.full(3, 0.5), found)
    assert np.ptp(seen) < 0.15 * seen.mean()


def test_a_dim_scene_gives_most_of_its_cast():
    warm = Grade(warmth=0.8)
    found = [
        matching_grade([speckles() * light], [grade(speckles() * light, warm)]).warmth
        for light in (0.4, 1)
    ]
    assert found == pytest.approx([0.8, 0.8], abs=0.15)


def test_blue_dusk_makes_a_daylight_picture_bluer_not_orange():
    noise = np.random.default_rng(5).normal(0, 0.05, (3000, 3))
    half = np.arange(3000)[:, None] % 2
    day = np.where(half, (0.45, 0.6, 0.85), (0.3, 0.38, 0.2)) + noise
    dusk = np.array((0.12, 0.15, 0.24)) + noise / 3
    found = matching_grade([day], [dusk])
    assert found.exposure < -1 and found.warmth < -0.3


def test_one_level_of_colour_in_a_scene_near_black_gives_no_strong_cast():
    scene = np.full((3000, 3), (4, 4, 5)) / 255
    found = matching_grade([np.full((3000, 3), 0.5)], [scene])
    assert abs(found.warmth) < 0.4 and abs(found.tint) < 0.4


def test_a_last_moment_of_a_clip_is_measured_there_and_not_at_its_start():
    video = SimpleNamespace(start=0, duration=4, fps=30)
    clip = SimpleNamespace(in_=3, out=4, speed=1, reverse=True, freeze=False)
    shot = Shot(1, clip, None, video, 0)
    assert 3.9 < shot.shown(0.5 / 30) < 4 - 1 / 30


def test_both_pictures_are_measured_at_the_moment_of_the_reel(folder):
    shots = [
        {"clip": "c002", "in": 0, "until": 2},
        {"clip": "c004", "in": 0, "until": 4},
    ]
    laid = {"clip": "c004", "in": 3, "from": 2, "to": 2.4, "box": BOX}
    pmag("build", json.dumps({"clips": shots, "insets": [laid]}))
    found = pmag("scene-light", 1)
    assert found["scene"]["light"] == pytest.approx(0.2, abs=0.05)
    assert found["filmed"]["light"] == pytest.approx(0.55, abs=0.05)


def test_every_shot_under_a_long_inset_counts(folder):
    dark, bright = (
        {"clip": clip, "in": 0, "until": until}
        for clip, until in (("c002", 0.5), ("c003", 1))
    )
    shots = [dark, bright, dark | {"until": 1.5}, bright | {"until": 2}]
    laid = {"clip": "c001", "in": 1, "from": 0, "to": 2, "box": BOX}
    pmag("build", json.dumps({"clips": shots, "insets": [laid]}))
    assert pmag("scene-light", 1)["over"] == [1, 2, 3, 4]


def test_the_part_of_an_inset_past_the_end_of_the_reel_does_not_count(folder):
    lay(**{"from": 1, "to": 3})
    pmag("build", json.dumps({"clips": [{"clip": "c002", "in": 2.5, "until": 1.5}]}))
    whole = pmag("scene-light", 1)
    assert whole["over"] == [1]
    assert whole["scene"]["light"] == pytest.approx(0.2, abs=0.05)


def test_an_inset_after_the_end_of_the_reel_is_refused_with_a_fix(folder):
    lay(**{"from": 2, "to": 3})
    pmag("build", json.dumps({"clips": [{"clip": "c002", "in": 0, "until": 1}]}))
    refused = CliRunner().invoke(app, ["scene-light", "1"])
    assert refused.exit_code and "after the end of the reel" in refused.output


def test_a_zone_without_its_cut_out_is_refused_with_the_command(folder):
    zone = {"object": {"at": [0.5, 0.5], "of": "things"}, "grade": {"exposure": 1}}
    lay({"zones": [zone]})
    refused = CliRunner().invoke(app, ["scene-light", "1"])
    assert refused.exit_code and "pmag cutouts" in refused.output
