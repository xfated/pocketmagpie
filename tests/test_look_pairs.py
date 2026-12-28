from pathlib import Path

import cv2
import numpy as np
import pytest
import test_brightness
import test_transitions
from helpers import fails, pmag

CUT = {"transition": "cut"}
WHOLE_REEL = test_brightness.WHOLE_REEL
INSET = {"clip": "c001", "in": 0, "box": {"width": 0.5, "height": 0.5}, **WHOLE_REEL}
TITLE = {"words": "HELLO", "font": "DejaVu Sans", "size": 0.2, "colour": "white"}
WORDS = {"effect": "text", "settings": TITLE, **WHOLE_REEL}
DARK = {"effect": "tone", "settings": {"exposure": -1}, **WHOLE_REEL}
change = test_brightness.change
trip = test_transitions.trip
folder = test_transitions.folder


@pytest.fixture
def two_shots(folder, monkeypatch):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    return folder


def pairs(*options):
    pmag("render", "--draft")
    return pmag("look-pairs", *options)["shots"]


def picture(path):
    return cv2.imread(path).astype(float)


def apart(pair):
    return np.abs(picture(pair["with"]) - picture(pair["without"])).mean()


def test_each_shot_has_one_pair_from_its_middle(two_shots):
    found = pairs()
    assert [
        (each["shot"], each["start"], each["end"], each["at"]) for each in found
    ] == [(1, 0.0, 0.5, 0.233), (2, 0.5, 1.1, 0.8)]


def test_words_and_insets_are_in_both_halves(two_shots, drawn):
    plain = [picture(each["without"]) for each in pairs()]
    change(two_shots, insets=[INSET], effects=[WORDS])
    for before, each in zip(plain, pairs(), strict=True):
        assert apart(each) < 1
        assert np.abs(picture(each["without"]) - before).mean() > 3


@pytest.mark.parametrize(
    "look",
    [
        {"effect": "vignette", "settings": {"amount": 1}},
        {"effect": "halftone", "settings": {"size": 0.04}},
        {"effect": "lens", "settings": {"bulge": 0.8}},
        {"effect": "tape", "settings": {"noise": 1, "lines": 1}},
        {"effect": "flicker", "settings": {"strength": 1, "dust": 1}},
    ],
    ids=lambda look: look["effect"],
)
def test_the_look_is_only_in_the_picture_with_it(two_shots, look):
    change(two_shots, insets=[INSET], effects=[look | WHOLE_REEL])
    assert max(map(apart, pairs())) > 1


def test_grades_are_only_in_the_picture_with_them(two_shots):
    pmag("edit", "grade", "--exposure", -1)
    assert min(map(apart, pairs())) > 10


def test_nothing_is_drawn_again_after_the_light_was_measured(two_shots):
    change(two_shots, effects=[DARK])
    test_brightness.light(two_shots)
    cache = two_shots.state / "cache"
    drawn = set(cache.rglob("*.mp4"))
    assert drawn
    pmag("look-pairs")
    assert set(cache.rglob("*.mp4")) == drawn


def test_the_longest_side_can_be_chosen(two_shots):
    [first, _] = pairs("--side", 160)
    assert max(picture(first["with"]).shape) == 160
    assert picture(first["with"]).shape == picture(first["without"]).shape


def test_a_draft_of_the_current_edit_is_needed(two_shots):
    assert "Fix: pmag draft" in fails("look-pairs")
    pmag("render", "--draft")
    pmag("edit", "grade", "--exposure", -1)
    videos = set(Path(two_shots.output).glob("*.mp4"))
    assert "Fix: pmag draft" in fails("look-pairs")
    assert set(Path(two_shots.output).glob("*.mp4")) == videos
