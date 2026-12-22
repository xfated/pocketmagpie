import json
from typing import get_args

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
    folder,
    seen,
    shots,
    trip,
)
from typer.testing import CliRunner

from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.insets import Paint
from pocketmagpie.layers.paint import painted_frames

__all__ = ["folder", "trip"]

WIDTH, HEIGHT, FRAMES = 90, 160, 10
SKY, GROUND = (90, 150, 210), (60, 110, 40)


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


DISC = [(0.1, 0.59), (0.33, 0.45), (0.56, 0.59), (0.33, 0.73)]
ON_WHITE = {"canvas": "#ffffff", "subject": DISC}
KINDS = get_args(Paint.model_fields["kind"].annotation)
ROWS, COLUMNS = np.mgrid[0:HEIGHT, 0:WIDTH]
AWAY = np.hypot(COLUMNS - 30, ROWS - 95)


def drawn_on(frame):
    return np.abs(frame[..., :3].astype(int) - 255).max(axis=2) > 40


def test_the_shot_under_it_shows_until_the_paint_has_covered_it_all(painted):
    cover = painted()[..., 3].astype(float).mean(axis=(1, 2)) / 255
    assert 0 < cover[0] < 0.7
    assert (np.diff(cover) > -0.01).all()
    assert cover[-2] == cover[-1] == 1


def test_the_finished_painting_has_the_colours_of_the_picture(painted, scene):
    last = painted(relief=0)[-1, ..., :3].astype(int)
    assert np.abs(last - scene).mean() < 12


@pytest.mark.parametrize("kind", KINDS)
def test_the_subject_is_drawn_before_the_background(painted, kind):
    frames = painted(kind=kind, tier="full", loose=0, **ON_WHITE)
    early, late = drawn_on(frames[2]), drawn_on(frames[-1])
    assert early[AWAY < 24].mean() > 1.4 * early[AWAY > 45].mean()
    assert late.sum() > early.sum() or kind == "outline"


@pytest.mark.parametrize("kind", KINDS)
def test_a_quick_one_draws_the_subject_and_leaves_the_rest(painted, kind):
    last = drawn_on(painted(kind=kind, tier="quick", **ON_WHITE)[-1])
    assert last[AWAY < 24].mean() > 0.04
    assert last[AWAY > 60].mean() < 0.02


def test_each_tier_covers_more_than_the_one_before(painted):
    covered = [
        drawn_on(painted(tier=tier, **ON_WHITE)[-1]).mean()
        for tier in ("quick", "medium", "full")
    ]
    assert covered[0] < covered[1] < covered[2]


def test_lines_are_light_over_a_shot_and_dark_on_white(painted):
    light = painted(kind="outline", subject=DISC)[-1]
    dark = painted(kind="outline", **ON_WHITE)[-1]
    drawn = light[..., 3] > 200
    assert light[drawn][:, :3].mean() > 220
    assert dark[drawn][:, :3].mean() < 60


@pytest.mark.parametrize("line", ["#ff8800", "#ffd400"])
def test_a_bright_line_on_a_light_page_still_shades_the_dark_parts(painted, line):
    frame = painted(kind="pencil", tier="full", line=line, loose=0, **ON_WHITE)[-1]
    inked = drawn_on(frame)
    assert inked[130:, 10:-10].mean() > inked[:50, 10:-10].mean()


@pytest.mark.parametrize("kind", ["pencil", "ink", "marker", "outline"])
def test_lines_are_light_on_a_black_canvas(painted, kind):
    frame = painted(kind=kind, tier="full", canvas="#000000", subject=DISC)[-1]
    assert (frame[..., :3].min(axis=2) > 150).sum() > 100


@pytest.fixture
def boat_on_plain_sea(tmp_path):
    def paint(kind):
        picture = np.full((HEIGHT, WIDTH, 3), 235, np.uint8)
        cv2.circle(picture, (45, 80), 8, (20, 20, 20), -1)
        still = tmp_path / "boat.png"
        cv2.imwrite(str(still), picture)
        around = [(0.4, 0.45), (0.6, 0.45), (0.6, 0.55), (0.4, 0.55)]
        made = painted_frames(
            still, 1, 1, Paint(kind=kind, canvas="#ffffff", subject=around)
        )
        return np.frombuffer(b"".join(made), np.uint8).reshape(HEIGHT, WIDTH, 4)

    return paint


@pytest.mark.parametrize("kind", ["ink", "pencil", "charcoal", "watercolour"])
def test_a_small_subject_on_a_plain_background_keeps_its_tone(boat_on_plain_sea, kind):
    frame = boat_on_plain_sea(kind)[..., :3].astype(int)
    assert frame[76:85, 41:50].mean() < 170
    assert frame[:50].mean() > 215


def test_an_outline_leaves_the_background_empty(painted):
    frame = painted(kind="outline", tier="full", loose=0, **ON_WHITE)[-1]
    assert not drawn_on(frame)[:, 70:].any()


@pytest.mark.parametrize("kind", KINDS)
def test_a_loose_hand_changes_every_kind(painted, kind):
    careful, loose = (
        painted(kind=kind, tier="quick", loose=loose, **ON_WHITE)[-1]
        for loose in (0, 1)
    )
    assert not np.array_equal(careful, loose)


@pytest.mark.parametrize(
    "subject",
    [
        [[0.48, 0.48], [0.52, 0.48], [0.52, 0.52], [0.48, 0.52]],
        [[0.3, 0.3], [0.7, 0.7], [0.7, 0.3], [0.3, 0.7]],
    ],
    ids=["tiny", "self-crossing"],
)
def test_any_subject_gets_an_outline(painted, subject):
    frame = painted(kind="outline", canvas="#ffffff", subject=subject)[-1]
    assert drawn_on(frame).any()


def test_the_pencil_draws_before_the_brush(painted):
    colours = painted(sketch=0.8, **ON_WHITE)[:4, ..., :3].astype(int)
    assert colours.min() < 200
    assert np.ptp(colours, axis=3).max() < 12


def test_the_same_seed_draws_the_same_and_another_seed_does_not(painted):
    assert np.array_equal(painted(seed=4), painted(seed=4))
    assert not np.array_equal(painted(seed=4), painted(seed=5))


@pytest.mark.parametrize("size", [(2, 2), (4, 300), (300, 4), (640, 36)])
@pytest.mark.parametrize("kind", KINDS)
def test_a_box_of_any_shape_can_be_drawn(tmp_path, size, kind):
    still = tmp_path / "still.png"
    chance = np.random.default_rng(1)
    cv2.imwrite(str(still), chance.integers(0, 255, (size[1], size[0], 3), np.uint8))
    [frame] = painted_frames(still, 1, 1, Paint(kind=kind, tier="quick"))
    assert len(frame) == size[0] * size[1] * 4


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
    built = pmag("build", json.dumps(shots(painted_inset(paint={"kind": "pencil"}))))
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["paint"] == {"kind": "pencil"}
    assert pmag("build", printed)["revision"] == built["revision"]


@pytest.mark.parametrize(
    ("more", "said"),
    [
        ({"freeze": False}, "holds still"),
        ({"fill": "white"}, "fill is not allowed with paint"),
        ({"flash": {}}, "flash is not allowed with paint"),
        ({"paint": {"kind": "pencil", "sketch": 0.2}}, "sketch is only for oil"),
        (
            {"paint": {"subject": [[0.2, 0.2], [0.5, 0.5], [0.8, 0.8]]}},
            "all on one line",
        ),
        ({"paint": {"hold": 0.6}}, "held for the inset's whole time"),
    ],
)
def test_paint_that_could_not_be_seen_is_refused(folder, more, said):
    refusal = build_refusal(shots(painted_inset(**more)))
    assert said in refusal
    assert "Fix:" in refusal
