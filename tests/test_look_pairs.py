import fcntl
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
import pytest
import test_brightness
import test_transitions
from helpers import fails, pmag

from pocketmagpie import sheets, state, workflows
from pocketmagpie.machines import turn_at_rendering
from pocketmagpie.render import render_step
from pocketmagpie.sheets import LookPairs
from pocketmagpie.state import Busy, Folder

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
    [_, second] = pairs()
    old = {half: Path(second[half]).read_bytes() for half in ("without", "with")}
    revision = pmag("edit", "grade", "--exposure", -1)["revision"]
    change(two_shots, insets=[INSET])
    pmag("render", "--draft")
    [newest] = pmag("look-pairs", "--shot", 2)["shots"]
    assert picture(newest["with"]).mean() < picture(second["without"]).mean() - 10
    pmag("set", "formats=square")
    pmag("render", "--draft")
    asked = ["look-pairs", "--revision", revision - 1, "--shot", 2]

    [same] = pmag(*asked)["shots"]
    [square] = pmag(*asked, "--format", "square")["shots"]

    assert (same["shot"], same["start"], same["at"]) == (2, 0.5, 0.8)
    for half, picture_before in old.items():
        assert same[half] == second[half]
        assert Path(same[half]).read_bytes() == picture_before
    assert Path(square["with"]).name == f"look-a-{revision - 1}-square-shot2-with.jpg"
    assert picture(square["with"]).shape[0] == picture(square["with"]).shape[1]


def test_what_has_no_draft_to_compare_is_refused(two_shots):
    pairs()
    revision = pmag("edit", "grade", "--exposure", -1)["revision"]
    for options, fix in (
        (["--shot", 0], "choose 1 to 2"),
        (["--shot", 3], "choose 1 to 2"),
        (["--alternative", "a"], "add --revision"),
        (["--revision", 1, "--alternative", "d"], "a, b or c"),
        (["--revision", 99], "There is no revision 99a"),
        (["--revision", revision], f"pmag edit restore {revision}"),
        (["--revision", revision - 1, "--format", "square"], "choose from"),
    ):
        assert fix in fails("look-pairs", *options)


def page_draws(folder):
    return sheets.look_pairs(folder, None, shot=1, for_page=True)


@pytest.fixture
def slow_page(two_shots, monkeypatch):
    pmag("render", "--draft")
    monkeypatch.setattr(state, "PATIENCE", 0.1)
    started, let_go = threading.Event(), threading.Event()
    draw = sheets.reel_frames

    def slowly(*args):
        started.set()
        assert let_go.wait(20)
        return draw(*args)

    monkeypatch.setattr(sheets, "reel_frames", slowly)
    with ThreadPoolExecutor() as pool:
        yield SlowPage(started, let_go, partial(pool.submit, page_draws, two_shots))
        let_go.set()


class SlowPage(NamedTuple):
    started: threading.Event
    let_go: threading.Event
    draws: Callable[[], Future[LookPairs]]

    def lets_go_soon(self):
        threading.Timer(0.4, self.let_go.set).start()


def test_a_render_and_the_page_wait_out_a_drawing_of_the_page(two_shots, slow_page):
    first = slow_page.draws()
    assert slow_page.started.wait(10)
    slow_page.lets_go_soon()
    assert page_draws(two_shots).shots
    assert first.result(10).shots

    slow_page.started.clear()
    slow_page.let_go.clear()
    second = slow_page.draws()
    assert slow_page.started.wait(10)
    slow_page.lets_go_soon()
    pmag("render", "--draft")
    assert second.result(10).shots


def test_a_render_goes_before_the_drawings_of_the_page_that_wait(two_shots, slow_page):
    drawing = slow_page.draws()
    assert slow_page.started.wait(10)
    waiting = slow_page.draws()
    render = threading.Thread(target=pmag, args=["render", "--draft"])
    render.start()

    with pytest.raises(Busy, match="A video is being made"):
        waiting.result(10)
    assert render.is_alive()
    slow_page.let_go.set()
    assert drawing.result(10).shots
    render.join(60)


def test_a_render_gives_up_on_a_page_that_never_ends(slow_page, monkeypatch):
    monkeypatch.setattr(state, "PAGE_DRAWS_PATIENCE_SECONDS", 0.3)
    slow_page.draws()
    assert slow_page.started.wait(10)
    assert "drawing a before and after" in fails("render", "--draft")


@contextmanager
def rendering_in_another_thread(folder, final):
    ready, done = threading.Event(), threading.Event()

    def hold():
        with turn_at_rendering(folder, render_step(folder, final=final)):
            ready.set()
            done.wait(20)

    with ThreadPoolExecutor() as pool:
        holding = pool.submit(hold)
        assert ready.wait(5)
        try:
            yield
        finally:
            done.set()
            holding.result(5)


def test_the_page_draws_nothing_while_a_render_runs(two_shots):
    settings = state.folder_settings(two_shots)
    settings.health.renders_at_once = 1
    settings.save(two_shots.state / "folder.json")
    pmag("render", "--draft")
    workflows.new_workflow(two_shots.root, "Grand", copy=True, chat_running=False)
    grand = Folder(two_shots.root, "grand")

    for folder, final, why in (
        (two_shots, False, "A video is being made"),
        (two_shots, True, "A video is being made"),
        (grand, False, "renders of other workflows"),
    ):
        with rendering_in_another_thread(folder, final):
            asked = time.monotonic()
            with pytest.raises(Busy, match=why):
                page_draws(two_shots)
            assert time.monotonic() - asked < 5
    wanted = render_step(two_shots, final=False).stamps / "render-wanted.lock"
    with (
        ThreadPoolExecutor() as pool,
        state.locked(wanted, kind=fcntl.LOCK_SH),
        pytest.raises(Busy, match="A video is being made"),
    ):
        pool.submit(page_draws, two_shots).result(10)
    assert page_draws(two_shots).shots
