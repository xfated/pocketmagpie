import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest
import test_brightness
import test_transitions
from helpers import fails, pmag

from pocketmagpie import sheets, state
from pocketmagpie.machines import turn_at_rendering
from pocketmagpie.render import render_step
from pocketmagpie.state import Busy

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


def test_one_shot_of_an_older_draft_leaves_the_other_pictures_alone(two_shots):
    pmag("set", "formats=reels_vertical,square")
    [first, second] = pairs()
    old = first["at"], Path(second["with"]).read_bytes()
    revision = pmag("edit", "grade", "--exposure", -1)["revision"]
    pmag("render", "--draft")
    [newest] = pmag("look-pairs", "--shot", 2)["shots"]
    assert picture(newest["with"]).mean() < picture(second["without"]).mean() - 10
    pmag("set", "formats=square")
    pmag("render", "--draft")
    asked = ["look-pairs", "--revision", revision - 1, "--shot", 2]

    [same] = pmag(*asked)["shots"]
    [square] = pmag(*asked, "--format", "square")["shots"]

    assert (same["shot"], same["start"], same["at"]) == (2, 0.5, 0.8)
    assert (same["with"], old[0]) == (second["with"], first["at"])
    assert Path(same["with"]).read_bytes() == old[1]
    assert Path(square["with"]).name == f"look-a-{revision - 1}-square-shot2-with.jpg"
    assert picture(square["with"]).shape[0] == picture(square["with"]).shape[1]


def test_what_has_no_draft_to_compare_is_refused(two_shots):
    pairs()
    revision = pmag("edit", "grade", "--exposure", -1)["revision"]
    for options, fix in (
        (["--shot", 0], "choose 1 to 2"),
        (["--shot", 3], "choose 1 to 2"),
        (["--alternative", "a"], "with --revision"),
        (["--revision", 1, "--alternative", "d"], "a, b or c"),
        (["--revision", 99], "There is no revision 99a"),
        (["--revision", revision], f"pmag edit restore {revision}"),
        (["--revision", revision - 1, "--format", "square"], "choose from"),
    ):
        assert fix in fails("look-pairs", *options)


def page_draws(folder):
    return sheets.look_pairs(folder, None, shot=1, for_page=True)


def test_a_render_and_the_page_wait_out_a_drawing_of_the_page(two_shots, monkeypatch):
    pmag("render", "--draft")
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    drawing = threading.Event()
    draw = sheets.reel_frames

    def slowly(*args):
        drawing.set()
        time.sleep(1)
        return draw(*args)

    monkeypatch.setattr(sheets, "reel_frames", slowly)
    shown = []

    def page_starts_drawing():
        drawing.clear()
        page = threading.Thread(target=lambda: shown.append(page_draws(two_shots)))
        page.start()
        assert drawing.wait(10)
        return page

    first = page_starts_drawing()
    assert page_draws(two_shots).shots
    first.join()

    second = page_starts_drawing()
    pmag("render", "--draft")
    second.join()

    assert len(shown) == 2


@pytest.mark.parametrize("final", [False, True], ids=["draft", "final"])
def test_the_page_draws_nothing_while_a_render_runs(two_shots, final):
    pmag("render", "--draft")
    rendering = turn_at_rendering(two_shots, render_step(two_shots, final=final))
    with rendering, pytest.raises(Busy, match="A video is being made"):
        page_draws(two_shots)
    assert page_draws(two_shots).shots
