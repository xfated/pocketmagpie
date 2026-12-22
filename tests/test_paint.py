import json
import shutil

import cv2
import numpy as np
import pytest
from helpers import pmag
from test_insets import (
    FPS,
    GREEN,
    box,
    build_refusal,
    draft_frames,
    seen,
    shots,
    trip,
)
from typer.testing import CliRunner

from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.insets import Paint
from pocketmagpie.layers.paint import painted_frames
from pocketmagpie.layers.strokes import Style, areas_of, planned_picture, strokes_for
from pocketmagpie.state import open_folder

__all__ = ["trip"]

WIDTH, HEIGHT, FRAMES = 90, 160, 10
SKY, GROUND = (90, 150, 210), (60, 110, 40)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


@pytest.fixture(scope="module")
def scene():
    picture = np.zeros((HEIGHT, WIDTH, 3), np.uint8)
    picture[:90], picture[90:] = SKY, GROUND
    cv2.circle(picture, (30, 95), 18, (220, 60, 50), -1)
    return picture


@pytest.fixture
def painted(tmp_path, scene):
    def paint(**settings):
        still = tmp_path / "still.png"
        cv2.imwrite(str(still), scene[..., ::-1])
        made = painted_frames(still, FRAMES, FRAMES - 1, Paint(**settings))
        flat = np.frombuffer(b"".join(made), np.uint8)
        return flat.reshape(FRAMES, HEIGHT, WIDTH, 4)

    return paint


def test_the_shot_under_it_shows_until_the_paint_has_covered_it_all(painted):
    cover = painted()[..., 3].astype(float).mean(axis=(1, 2)) / 255
    assert 0 < cover[0] < 0.7
    assert (np.diff(cover) > -0.01).all()
    assert cover[-2] == cover[-1] == 1


def test_the_finished_painting_has_the_colours_of_the_picture(painted, scene):
    last = painted(relief=0)[-1, ..., :3].astype(int)
    assert np.abs(last - scene).mean() < 12


def test_a_plain_canvas_shows_where_nothing_is_painted_yet(painted):
    first = painted(canvas="#ffffff")[0]
    assert (first[..., 3] == 255).all()
    assert (first[..., :3] == 255).all(axis=2).mean() > 0.2


def test_the_pencil_draws_before_the_brush(painted):
    colours = painted(canvas="#ffffff", sketch=0.8)[:4, ..., :3].astype(int)
    assert colours.min() < 230
    assert np.ptp(colours, axis=3).max() < 6


def test_the_same_seed_paints_the_same_and_another_seed_does_not(painted):
    assert np.array_equal(painted(seed=4), painted(seed=4))
    assert not np.array_equal(painted(seed=4), painted(seed=5))


def planned(scene, **changed):
    style = Style(
        **{"brush": 0.055, "detail": 1, "loose": 0.6, "focus": None} | changed
    )
    chance = np.random.default_rng(1)
    plan = planned_picture(scene)
    return strokes_for(plan, areas_of(plan, style.focus, chance), style, chance)


def test_wide_brushes_go_all_over_the_picture_before_the_fine_ones(scene):
    strokes = planned(scene)
    widest = max(each.width for each in strokes)
    blocking_in = [each for each in strokes if each.width > 0.6 * widest]
    tops = np.array([each.points[0, 1] for each in blocking_in])
    starts = np.array([each.starts for each in blocking_in])
    assert abs(np.corrcoef(tops, starts)[0, 1]) < 0.8
    fine = [each.starts for each in strokes if each.width < 0.15 * widest]
    assert min(fine) > np.median(starts)


def test_less_detail_leaves_out_the_fine_brushes(scene):
    narrowest = [min(each.width for each in planned(scene, detail=d)) for d in (0, 1)]
    assert narrowest[0] > 5 * narrowest[1]


def painted_inset(**more):
    return {
        "clip": GREEN,
        "in": 0,
        "freeze": True,
        "from": 0.1,
        "to": 0.5,
        "box": box(0.5, 0.5, 1, 1),
        "paint": {},
    } | more


def test_an_inset_is_painted_over_the_shot_and_is_whole_at_the_cut(folder):
    pmag("build", json.dumps(shots(painted_inset(paint={"relief": 0}))))
    frames = draft_frames()
    places = [(x, y) for x in (0.1, 0.5, 0.9) for y in (0.1, 0.5, 0.9)]
    at_first = {seen(frames, 3, x, y) for x, y in places}
    last = frames[round(0.5 * FPS) - 1].astype(int)
    whole = last[..., 1] - last[..., [0, 2]].max(axis=2)
    assert "red" in at_first
    assert (whole > 40).all()
    assert seen(frames, round(0.5 * FPS), 0.5, 0.5) == "blue"


def test_paint_is_saved_only_when_given_and_prints_what_was_set(folder):
    pmag("build", json.dumps(shots(painted_inset(paint=None))))
    assert "paint" not in load_revision(folder).fingerprinted()["insets"][0]
    built = pmag("build", json.dumps(shots(painted_inset(paint={"sketch": 0.4}))))
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["paint"] == {"sketch": 0.4}
    assert pmag("build", printed)["revision"] == built["revision"]


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ({"freeze": False}, "holds still"),
        ({"fill": "white"}, "fill is not allowed with paint"),
        ({"flash": {}}, "flash is not allowed with paint"),
        ({"paint": {"hold": 0.6}}, "held for the inset's whole time"),
    ],
)
def test_paint_that_could_not_be_seen_is_refused(folder, more, said):
    refusal = build_refusal(shots(painted_inset(**more)))
    assert said in refusal
    assert "Fix:" in refusal
