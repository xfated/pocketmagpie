import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import (
    BLUE,
    GREEN,
    box,
    draft_frames,
    folder,
    named_colour,
    shots,
    trip,
)
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.compose import (
    NoiseStill,
    Through,
    _cut_out_enlarged,
    _outlined,
)
from pocketmagpie.insets import Outline
from pocketmagpie.steady import Held
from pocketmagpie.tools import run_tool

__all__ = ["folder", "trip"]

FRAME_HIGH = 320
ROW = 160
AT = 12
EDGE_COLUMN = 90


def split_screen(edge=0.5, *later, **more):
    matte = {"matte": "string", "settings": {"x": edge, "rest": edge}}
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.6, 0.6),
        "matte": matte,
    }
    return shots(inset | more, *later)


def rendered(plan):
    pmag("build", json.dumps(plan))
    return draft_frames()


def white(pixels):
    return (np.asarray(pixels, int) > 180).all(axis=-1)


def test_an_outline_is_drawn_along_the_edge_of_the_matte_with_its_width(folder):
    plain = rendered(split_screen())
    lined = rendered(split_screen(outline={"width": 0.02}))
    assert len(lined) == len(plain)
    [columns] = np.nonzero(white(lined[AT, ROW]))
    assert abs(len(columns) - 0.02 * FRAME_HIGH) <= 1.5
    assert abs(columns.mean() + 0.5 - EDGE_COLUMN) <= 1.5
    changed = np.abs(lined[AT].astype(int) - plain[AT]).max(axis=-1)
    changed[:, EDGE_COLUMN - 6 : EDGE_COLUMN + 6] = 0
    assert changed.max() <= 4
    assert named_colour(lined[AT, ROW, EDGE_COLUMN + 10]) == "green"


def test_no_outline_is_drawn_where_the_matte_meets_the_box(folder):
    frames = rendered(split_screen(0, outline={"width": 0.02, "colour": "white"}))
    assert not white(frames[AT]).any()


def test_a_later_inset_lies_over_an_outline(folder):
    over = {
        "clip": BLUE,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.2, 0.1),
    }
    frames = rendered(split_screen(0.5, over, outline={"width": 0.02}, shadow={}))
    assert named_colour(frames[AT, ROW, EDGE_COLUMN]) == "blue"
    assert white(frames[AT, 100, EDGE_COLUMN - 3 : EDGE_COLUMN + 3]).any()


@pytest.mark.parametrize(
    ("matte", "says"),
    [
        (None, "outline draws the edge of the matte"),
        ({"matte": "wipe", "soft": 0.1}, "soft"),
    ],
)
def test_an_outline_without_a_sharp_matte_is_refused(folder, matte, says):
    refusal = fails("build", json.dumps(split_screen(matte=matte, outline={})))
    assert says in refusal
    assert "Fix: " in refusal


def test_an_outline_comes_back_from_what_build_prints(folder):
    built = pmag("build", json.dumps(split_screen(outline={})))
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["outline"] == {}
    assert pmag("build", printed)["revision"] == built["revision"]


def grown_by_its_line(tmp_path, cut_out, enlarged, torn=0):
    small = tmp_path / "cut-out.png"
    cv2.imwrite(str(small), np.uint8(cut_out) * 255)
    matte = "[0:V:0]scale=300:600:flags=bilinear,format=gray"
    line = Outline(width=0.0025, torn=torn)
    still = NoiseStill((300, 600), tmp_path, 30)
    _, grown = _outlined("null", matte, line, 1280, "edge", "", enlarged, still)
    unused = "[edge_core]nullsink"
    raw = run_tool(
        "ffmpeg",
        *("-i", small, "-filter_complex", f"{grown}[line];{unused}", "-map", "[line]"),
        *("-pix_fmt", "gray", "-f", "rawvideo"),
        allow_stills=True,
    )
    return np.frombuffer(raw, np.uint8).reshape(600, 300)[100:500] / 255


def test_the_edge_of_a_line_round_an_enlarged_cut_out_has_no_steps(tmp_path):
    rows, columns = np.mgrid[:200, :100]
    lit = grown_by_its_line(tmp_path, columns + 0.3 * rows > 60, enlarged=3)
    edge = 300 - lit.sum(axis=1)
    straight = np.polyval(np.polyfit(range(400), edge, 1), range(400))
    assert np.abs(edge - straight).max() < 0.9


def test_a_thin_part_of_a_cut_out_that_is_not_enlarged_keeps_its_line(tmp_path):
    strip = abs(np.mgrid[:600, :300][1] - 150) < 2
    assert grown_by_its_line(tmp_path, strip, enlarged=1).sum(axis=1).min() > 4


def test_a_torn_line_never_lies_inside_a_small_part_of_the_matte(tmp_path):
    rows, columns = np.mgrid[:600, :300]
    specks = (rows % 25 < 3) & (columns % 25 < 3)
    lit = grown_by_its_line(tmp_path, specks, enlarged=1, torn=1)
    assert lit[specks[100:500]].min() > 0.99


@pytest.mark.parametrize(
    ("scale", "cells", "steady", "enlarged"),
    [
        (1, False, None, 2),
        (0.25, False, None, 0.5),
        (1, True, None, 1),
        (0.5, False, Held(hold=1, enlarge=1.5), 1.5),
    ],
    ids=["whole frame", "small box", "cells", "held and enlarged"],
)
def test_a_cut_out_is_enlarged_by_how_large_it_is_drawn(scale, cells, steady, enlarged):
    file = SimpleNamespace(video=SimpleNamespace(width=1080, height=1920))
    matte = SimpleNamespace(matte="subject", cells=cells)
    drawn = round(720 * scale), round(1280 * scale)
    framing = Through((0, 0, 1, 1), drawn, "0:0", False)
    inset = SimpleNamespace(matte=matte, steady=steady)
    assert _cut_out_enlarged(inset, file, framing) == pytest.approx(enlarged, abs=0.01)


@pytest.mark.parametrize("over", ["box", "frame"])
def test_a_torn_line_lies_outside_the_matte_and_is_ragged(folder, over):
    outline = {"width": 0.02, "torn": 0.6}
    frames = rendered(split_screen(outline=outline, matte_over=over))
    rows = frames[AT, 80:240]
    lit = white(rows)
    assert not lit[:, EDGE_COLUMN + 2 :].any()
    assert lit[:, EDGE_COLUMN - 1].all()
    outer = lit.argmax(axis=1)
    assert np.mean(EDGE_COLUMN - outer) == pytest.approx(0.02 * FRAME_HIGH, abs=2)
    assert outer.std() > 0.7
    assert named_colour(rows[80, EDGE_COLUMN + 3]) == "green"
    assert all(named_colour(row[at - 4]) == "red" for row, at in zip(rows, outer))


@pytest.mark.parametrize("edge", [0, 1])
def test_no_torn_line_is_drawn_along_the_edge_of_the_box(folder, edge):
    outline = {"width": 0.02, "torn": 1}
    frames = rendered(split_screen(edge, outline=outline))
    assert not white(frames[AT]).any()


def test_a_torn_line_and_a_print_come_back_from_what_build_prints(folder):
    plan = split_screen(outline={"torn": 0.5}, print={"grey": 0.2})
    built = pmag("build", json.dumps(plan))
    printed = CliRunner().invoke(app, ["build"]).stdout
    inset = json.loads(printed)["insets"][0]
    assert inset["outline"] == {"torn": 0.5}
    assert inset["print"] == {"grey": 0.2}
    assert pmag("build", printed)["revision"] == built["revision"]
