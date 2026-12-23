import json

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import (
    GREEN,
    RED,
    box,
    draft_frames,
    folder,
    shots,
    trip,
)
from typer.testing import CliRunner

from pocketmagpie import mattes
from pocketmagpie.cli import app
from pocketmagpie.effects.base import Mask, drawn_matte
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import Source

__all__ = ["folder", "trip"]

FPS = 30
WIDE, HIGH = 120, 200
STARTS = 1.0
FRAMES = 60
REST_AT = WIDE / 2
HELD_ROW = HIGH // 2
LET_GO_SLOT = 30
SETTLE = 0.5


def keys(*pairs):
    return [{"at": at, "value": value} for at, value in pairs]


PULL = keys((1, 0.8), (1.5, 0.2), (2, 0.2))


def drawn(cache, skipped=0, **settings):
    mask = Mask(matte="string", settings={"settle": SETTLE} | settings)
    source = Source(cache, "c001", 0, False, STARTS, FRAMES, skipped)
    graph = drawn_matte(mask, (WIDE, HIGH), FPS, FRAMES - skipped, cache, source)
    raw = run_tool(
        "ffmpeg", "-filter_complex", graph, "-f", "rawvideo", "-pix_fmt", "gray"
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, HIGH, WIDE) / 255


def edge_of_rows(frame):
    return (1 - frame).sum(axis=1)


@pytest.fixture(scope="module")
def pulled(tmp_path_factory):
    return drawn(tmp_path_factory.mktemp("string"), x=PULL)


def test_the_line_stands_at_rest_until_the_pull_reaches_it(pulled):
    assert len(pulled) == FRAMES
    assert edge_of_rows(pulled[0]) == pytest.approx(np.full(HIGH, REST_AT), abs=0.1)


def test_the_line_is_straight_from_the_ends_of_the_box_to_the_pulled_point(pulled):
    edges = edge_of_rows(pulled[20])
    assert edges[HELD_ROW] == pytest.approx(0.2 * WIDE, abs=2)
    half_way = (REST_AT + 0.2 * WIDE) / 2
    assert edges[[HIGH // 4, 3 * HIGH // 4]] == pytest.approx([half_way] * 2, abs=1)
    assert edges[[0, -1]] == pytest.approx([REST_AT] * 2, abs=1)


def test_let_go_the_line_comes_to_rest_without_passing_it(pulled):
    held = np.array([edge_of_rows(each)[HELD_ROW] for each in pulled[LET_GO_SLOT:]])
    assert abs(held[1] - held[0]) < 4
    assert (np.diff(held) > -0.1).all()
    assert held.max() <= REST_AT + 0.1
    assert held[round(SETTLE * FPS) :] == pytest.approx(REST_AT, abs=1)


def test_a_level_line_is_white_below_and_pulled_by_y(tmp_path):
    [frame] = drawn(tmp_path, line="level", y=0.3, x=0.25)[:1]
    black = (1 - frame).sum(axis=0)
    assert black[WIDE // 4] == pytest.approx(0.3 * HIGH, abs=3)
    assert black[[0, -1]] == pytest.approx([HIGH / 2] * 2, abs=2)
    assert frame[-1].min() == 1


def test_a_plain_pull_holds_the_line_all_the_time(tmp_path):
    frames = drawn(tmp_path, x=0.2)
    assert [edge_of_rows(frames[n])[HELD_ROW] for n in (0, -1)] == pytest.approx(
        [0.2 * WIDE] * 2, abs=2
    )


def straight_at(frame, edge):
    assert edge_of_rows(frame) == pytest.approx(np.full(HIGH, edge), abs=0.6)


def test_rest_keys_move_a_line_that_nothing_pulls_and_take_it_off_the_box(tmp_path):
    frames = drawn(tmp_path, rest=keys((1, 0.2), (2, 0.8), (2.5, 1.3)))
    for number, edge in [(0, 0.2), (15, 0.5), (30, 0.8), (50, 1)]:
        straight_at(frames[number], edge * WIDE)


def test_a_falling_line_is_caught_by_a_point_and_lies_at_rest_after_it(tmp_path):
    frames = drawn(
        tmp_path,
        line="level",
        rest=keys((1, 0.2), (2, 0.8)),
        y=keys((1, 0.5), (2, 0.5)),
    )
    edges = (1 - frames).sum(axis=1)
    middle, end = edges[:, WIDE // 2], edges[:, 0]
    assert middle[[0, 10]] == pytest.approx(end[[0, 10]], abs=0.6)
    assert middle[[20, 30]] == pytest.approx([HIGH / 2] * 2, abs=3)
    assert end[30] == pytest.approx(0.8 * HIGH, abs=2)
    straight = np.full(WIDE, 0.8 * HIGH)
    assert edges[30 + round(SETTLE * FPS) + 1] == pytest.approx(straight, abs=1)


def test_a_line_slips_off_the_point_early_without_a_jump(tmp_path):
    pull = keys((1, 0.5), (1.5, 1), (2, 1))
    frames = drawn(tmp_path, x=pull, slips=0.1, round=0)
    held = np.array([edge_of_rows(frame)[HELD_ROW] for frame in frames])
    assert held.max() == pytest.approx(REST_AT + 0.1 * HIGH, abs=1)
    assert np.abs(np.diff(held)).max() < 4.5
    assert held[25:] == pytest.approx(REST_AT, abs=1)


def test_swell_pulls_a_soft_hump_of_the_asked_width(tmp_path):
    edges = edge_of_rows(drawn(tmp_path, x=0.8, swell=0.1)[0])
    peak, width = 0.3 * WIDE, round(0.1 * HIGH)
    near = edges[[HELD_ROW - 2, HELD_ROW + 1]]
    assert near == pytest.approx([REST_AT + peak] * 2, abs=0.5)
    at_the_width = edges[[HELD_ROW - width, HELD_ROW + width - 1]]
    assert at_the_width == pytest.approx([REST_AT + peak / np.e] * 2, abs=1)
    assert edges[[0, -1]] == pytest.approx([REST_AT] * 2, abs=0.5)


def test_waves_move_within_their_height_and_are_the_same_after_a_cut(tmp_path):
    waves = {"height": 0.05, "length": 0.25, "seconds": 1}
    frames = drawn(tmp_path, waves=waves)
    away = np.array([edge_of_rows(frame) for frame in frames]) - REST_AT
    assert 5 < np.abs(away).max() <= 0.05 * HIGH + 0.5
    assert np.abs(away[10] - away[0]).max() > 3
    assert np.array_equal(drawn(tmp_path, skipped=20, waves=waves), frames[20:])


def test_the_line_and_the_pull_are_still_listed_as_keyed():
    listed = json.loads(
        CliRunner().invoke(app, ["transitions", "string", "--json"]).stdout
    )
    assert listed["keyed"] == ["rest", "x", "y"]


def test_new_settings_are_not_saved_when_left_out():
    plain = {
        "line": "upright",
        "rest": 0.5,
        "x": 0.5,
        "y": 0.5,
        "round": 0.01,
        "settle": 0.8,
    }
    assert mattes.check("string", {}) == plain
    moving = mattes.check("string", {"rest": keys((1, 0.2), (2, 0.8))})
    assert "x" not in moving
    assert moving["y"] == 0.5
    assert mattes.check("string", moving) == moving


WHOLE = box(0.5, 0.5, 1, 1)


def pulled_inset(**settings):
    return shots(
        {
            "clip": GREEN,
            "in": 0,
            "from": 0.2,
            "to": 0.8,
            "box": WHOLE,
            "window": True,
            "matte": {"matte": "string", "settings": settings},
        }
    )


def test_the_pull_goes_on_evenly_over_a_cut_under_the_inset(folder):
    pmag("build", json.dumps(pulled_inset(rest=0.8, x=keys((0.3, 0.9), (0.7, 0.1)))))
    green = draft_frames()[14:19, 160, :, 1].astype(int) > 90
    lines = green.argmax(axis=1) / green.shape[1]
    assert lines == pytest.approx(
        [0.9 - 0.8 * (n - 9) / 12 for n in range(14, 19)], abs=0.03
    )


@pytest.mark.parametrize(
    ("settings", "says"),
    [
        ({"x": keys((0.3, 0.9), (1.5, 0.1))}, "outside the inset's time"),
        ({"x": keys((0.3, 0.9), (0.6, 0.7))}, "the line would never move"),
        ({"rest": keys((0.3, 0.9), (0.6, 0.7)), "x": 0.2}, "never meets the line"),
        ({"rest": 1.2}, "only keys go outside the box"),
        ({"swell": 0.2, "round": 0.1}, "round would change nothing"),
        ({"rest": keys((0.6, 0.2), (1, 0.8)), "swell": 0.2}, "nothing pulls the line"),
        ({"line": "level", "x": PULL, "swell": 0.2}, "nothing pulls the line"),
        ({"x": 0.8, "slips": 0.1}, "slips needs a line that is pulled"),
    ],
)
def test_string_keys_that_can_not_work_are_refused(folder, settings, says):
    refusal = fails("build", json.dumps(pulled_inset(**settings)))
    assert says in refusal
    assert "Fix: " in refusal


@pytest.mark.parametrize(
    "plan",
    [
        {
            "effects": [
                {
                    "effect": "flat",
                    "from": 0,
                    "to": 0.5,
                    "settings": {"colour": "white", "mask": {"matte": "string"}},
                }
            ]
        },
        {
            "clips": [
                {
                    "clip": RED,
                    "in": 1,
                    "until": 0.5,
                    "then": {
                        "transition": "reveal",
                        "settings": {"matte": {"matte": "string"}},
                    },
                },
                {"clip": GREEN, "in": 1, "until": 1.1},
            ]
        },
    ],
)
def test_string_outside_an_inset_is_refused(folder, plan):
    pmag("build", json.dumps(shots()))
    refusal = fails("build", json.dumps(plan))
    assert "string works only as an inset's matte" in refusal
    assert "cuts objects" not in refusal


def test_string_keys_take_beats_and_come_back_from_what_build_prints(folder):
    plan = pulled_inset(x=keys(("0b", 0.5)))
    plan["insets"][0]["to"] = 1.1
    built = pmag("build", json.dumps(plan))
    printed = CliRunner().invoke(app, ["build"]).stdout
    [shown] = json.loads(printed)["insets"]
    assert shown["matte"]["settings"]["x"][0]["at"] > 0
    assert pmag("build", printed)["revision"] == built["revision"]
