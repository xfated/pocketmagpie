import json

import numpy as np
import pytest
from helpers import fails, pmag, save_fake_cutouts
from test_insets import (
    FPS,
    GREEN,
    RAMP,
    draft_frames,
    folder,
    shots,
    trip,
)
from test_string_matte import HIGH, WIDE, keys

from pocketmagpie import mattes, techniques
from pocketmagpie.cutouts import Of
from pocketmagpie.effects.base import Mask, drawn_matte
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import Source

__all__ = ["folder", "trip"]

STARTS = 1.0
FRAMES = 60
GAP = 4
HORN_TOP, BODY_TOP = 60, 130
LEFT_HORN, RIGHT_HORN, BODY = (30, 45), (75, 90), (20, 100)
AT_REST = 140
LINE = {"line": "level", "rest": AT_REST / HIGH, "round": 0}


def horns(across=0):
    area = np.zeros((HIGH, WIDE), bool)
    for left, right in (LEFT_HORN, RIGHT_HORN):
        area[HORN_TOP : BODY_TOP + 20, left + across : right + across] = True
    area[BODY_TOP:, BODY[0] + across : BODY[1] + across] = True
    return area


def standing(frame):
    return horns()


def drawn(cache, cut_out=standing, over=None, **settings):
    mask = Mask(
        matte="string",
        settings=LINE
        | {"over": {"inset": 2, "gap": GAP / HIGH} | (over or {})}
        | settings,
    )

    def on_frame(reel_frame):
        return cut_out(reel_frame - round(STARTS * FPS))

    source = Source(
        cache, "c001", 0, False, STARTS, FRAMES, 0, cut_outs=lambda number: on_frame
    )
    graph = drawn_matte(mask, (WIDE, HIGH), FPS, FRAMES, cache, source)
    raw = run_tool(
        "ffmpeg", "-filter_complex", graph, "-f", "rawvideo", "-pix_fmt", "gray"
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, HIGH, WIDE) / 255


def line_rows(frame):
    return (1 - frame).sum(axis=0)


def straight(frame, row=AT_REST):
    assert line_rows(frame) == pytest.approx(np.full(WIDE, row), abs=0.6)


def test_the_line_lies_on_the_horns_and_runs_straight_between_and_to_the_ends(
    tmp_path,
):
    rows = line_rows(drawn(tmp_path)[30])
    on_the_horns = HORN_TOP - GAP
    assert rows[LEFT_HORN[0] : RIGHT_HORN[1]] == pytest.approx(on_the_horns, abs=0.6)
    end_to_horn = (AT_REST + on_the_horns) / 2
    assert rows[(LEFT_HORN[0] - GAP) // 2] == pytest.approx(end_to_horn, abs=4)
    assert rows[[0, -1]] == pytest.approx([AT_REST] * 2, abs=4)
    cut = horns()
    tops = np.where(cut.any(axis=0), cut.argmax(axis=0), HIGH)
    assert (rows <= tops).all()


def test_a_rounded_line_still_never_crosses_the_cut_out(tmp_path):
    rows = line_rows(drawn(tmp_path, round=0.03)[30])
    cut = horns()
    assert (rows <= np.where(cut.any(axis=0), cut.argmax(axis=0), HIGH)).all()
    assert rows[[0, -1]] == pytest.approx([AT_REST] * 2, abs=4)


def arriving(frame):
    if not 15 <= frame < 45:
        return None
    return horns(across=(frame - 15) // 2 - 7)


def test_the_line_follows_the_cut_out_and_is_at_rest_without_it(tmp_path):
    frames = drawn(tmp_path, arriving)
    straight(frames[0])
    straight(frames[-1])
    horn_at = [np.argmin(line_rows(frames[n])) for n in (22, 40)]
    assert horn_at[1] - horn_at[0] == pytest.approx(9, abs=2)
    heights = np.array([line_rows(frame).min() for frame in frames])
    assert np.abs(np.diff(heights)).max() < 25


def test_let_go_the_line_comes_to_rest_without_a_jump(tmp_path):
    frames = drawn(tmp_path, over={"until": 2}, settle=0.5)
    heights = np.array([line_rows(frame)[60] for frame in frames])
    assert heights[30] == pytest.approx(HORN_TOP - GAP, abs=0.6)
    assert np.abs(np.diff(heights[30:])).max() < 16
    assert (np.diff(heights[30:]) > -0.1).all()
    straight(frames[30 + round(0.5 * FPS) + 1])


def test_a_rest_that_passes_the_cut_out_leaves_the_line_straight(tmp_path):
    past = keys((1, AT_REST / HIGH), (2, (HORN_TOP - 3 * GAP) / HIGH))
    frames = drawn(tmp_path, rest=past)
    straight(frames[-1], HORN_TOP - 3 * GAP)


@pytest.mark.parametrize(
    ("line", "side", "turned"),
    [
        ("level", "bottom", lambda area: area[::-1]),
        ("upright", "left", lambda area: area.T),
        ("upright", "right", lambda area: area.T[:, ::-1]),
    ],
)
def test_each_side_of_the_cut_out_can_be_passed(tmp_path, line, side, turned):
    square = np.zeros((HIGH, WIDE), bool)
    if line == "level":
        square[60:90, 40:80] = True
    else:
        square[80:120, 30:60] = True
    cut = square[::-1] if side == "bottom" else square
    if side == "right":
        cut = square[:, ::-1]
    rest = 0.8 if side in ("top", "left") else 0.2
    frame = drawn(tmp_path, lambda _: cut, over={"side": side}, line=line, rest=rest)[
        30
    ]
    black = frame < 0.5
    before_the_line = side in ("bottom", "right")
    assert (black[cut] == before_the_line).all()


@pytest.mark.parametrize(
    ("given", "named"),
    [
        ({"y": 0.3}, "y"),
        ({"slips": 0.1}, "slips"),
        ({"swell": 0.2}, "swell"),
        ({"over": {"inset": 1, "side": "left"}}, "side"),
    ],
)
def test_what_cannot_go_with_over_is_refused_with_a_fix(given, named):
    settings = LINE | {"over": {"inset": 1}} | given
    with pytest.raises(ValueError, match=f"{named}.*Fix"):
        mattes.check("string", settings)


def the_subject(**settings):
    pieces = [{"at": [0.5, 0.5], "lands": 0.2}]
    return {"matte": "subject", "settings": {"pieces": pieces, **settings}}


def cut_out_inset(**more):
    return {
        "clip": RAMP,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "window": True,
        "matte": the_subject(),
    } | more


def line_inset(over, **more):
    return {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "window": True,
        "matte": {
            "matte": "string",
            "settings": {"line": "level", "rest": 0.7, "round": 0, "over": over},
        },
    } | more


@pytest.mark.parametrize(
    ("over", "other", "line", "said"),
    [
        ({"inset": 3}, {}, {}, "no inset 3"),
        ({"inset": 1}, {}, {}, "itself"),
        ({"inset": 2}, {"matte": None}, {}, "no subject matte"),
        ({"inset": 2}, {"from": 0.8, "to": 1}, {}, "never on screen"),
        ({"inset": 2}, {"in_shot": True}, {}, "in_shot"),
        ({"inset": 2, "until": 0.9}, {}, {}, "until"),
        ({"inset": 2}, {"matte": the_subject(ahead="left")}, {}, "ahead"),
        (
            {"inset": 2},
            {"matte": the_subject() | {"cells": {"columns": 4, "rows": 4}}},
            {},
            "cells",
        ),
        (
            {"inset": 2},
            {"within": {"matte": "string", "settings": {"line": "level", "rest": 0.6}}},
            {},
            "within",
        ),
        (
            {"inset": 2},
            {},
            {
                "window": False,
                "box": {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5},
            },
            "matte_over",
        ),
    ],
)
def test_build_refuses_a_line_that_cannot_lie_over_the_other_inset(
    folder, over, other, line, said
):
    plan = shots(line_inset(over, **line), cut_out_inset(**other))
    message = fails("build", json.dumps(plan))
    assert said in message and "Fix:" in message


SQUARE = (0.375, 0.375, 0.625, 0.625)


def a_square(shape):
    high, wide = shape
    area = np.zeros(shape, bool)
    left, top, right, bottom = SQUARE
    area[
        round(top * high) : round(bottom * high),
        round(left * wide) : round(right * wide),
    ] = True
    return area


def with_a_speck(shape):
    area = a_square(shape)
    area[5:9, 100:104] = True
    return area


@pytest.mark.parametrize(
    "placed",
    [
        {},
        {"window": False, "box": {"x": 0.5, "y": 0.4, "width": 0.6, "height": 0.6}},
    ],
)
def test_the_line_lies_over_the_cut_out_where_the_other_inset_shows_it(folder, placed):
    plan = shots(line_inset({"inset": 2, "gap": 0}), cut_out_inset(**placed))
    pmag("build", json.dumps(plan))
    refusal = fails("render", "--draft")
    assert "pmag cutouts c004" in refusal
    save_the_square(folder)
    pmag("render", "--draft")
    assert_the_green_starts_level_with_the_grey(draft_frames()[10])


def test_the_line_keeps_its_gap_to_a_cut_out_that_is_grown(folder):
    line = line_inset({"inset": 2, "gap": 0.1})
    grown = cut_out_inset(matte=the_subject(dilate=0.05))
    save_the_square(folder)
    pmag("build", json.dumps(shots(line, grown)))
    pmag("render", "--draft")
    red, green, blue = (draft_frames()[10][..., n].astype(int) for n in range(3))
    middle = green.shape[1] // 2
    is_green = (green > 80) & (red < 80) & (blue < 80)
    assert is_green[: green.shape[0] // 2, middle].sum() == pytest.approx(
        0.1 * green.shape[0], abs=3
    )


def save_the_square(folder):
    save_fake_cutouts(
        folder,
        "c004",
        0,
        0.6,
        Of.things,
        (0.5, 0.5),
        (240, 320),
        lambda _: with_a_speck((240, 320)),
    )


def assert_the_green_starts_level_with_the_grey(frame):
    red, green, blue = (frame[..., n].astype(int) for n in range(3))
    is_green = (green > 80) & (red < 80) & (blue < 80)
    is_grey = (abs(red - green) < 12) & (abs(green - blue) < 12) & (green > 15)
    below_the_speck = 20
    top = below_the_speck + np.argmax(is_grey[below_the_speck:, 90])
    left = np.argmax(is_grey[top + 30])
    assert np.argmax(is_green[:, left - 6]) == pytest.approx(top, abs=12)


def test_a_saved_technique_moves_until_and_counts_its_own_insets():
    over = {"inset": 3, "until": 2.5}
    plan = {
        "clips": [
            {"clip": "c001", "in": 0, "until": 1},
            {"clip": "c002", "in": 0, "until": 3},
        ],
        "insets": [
            {"clip": "c003", "from": 0, "to": 1},
            {
                "clip": "c004",
                "from": 1,
                "to": 3,
                "matte": {"matte": "string", "settings": {"over": over}},
            },
            {"clip": "c005", "from": 1, "to": 3},
        ],
    }
    fragment = techniques._cut_out(plan, 2, 2, 30).fragment
    line = fragment["insets"][0]["matte"]["settings"]["over"]
    assert line == {"inset": 2, "until": 1.5}
