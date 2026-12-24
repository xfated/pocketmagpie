import json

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
from pocketmagpie.compose import _outlined
from pocketmagpie.insets import Outline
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


def test_the_edge_of_a_line_round_a_cut_out_has_no_steps(tmp_path):
    rows, columns = np.mgrid[:200, :100]
    small = tmp_path / "cut-out.png"
    cv2.imwrite(str(small), np.uint8(columns + 0.3 * rows > 60) * 255)
    matte = "[0:V:0]scale=300:600:flags=bilinear,format=gray"
    line = Outline(width=0.0025)
    _, grown = _outlined("null", matte, line, 1280, "edge", "", along_a_cut_out=True)
    unused = "[edge_core]nullsink"
    raw = run_tool(
        "ffmpeg",
        *("-i", small, "-filter_complex", f"{grown}[line];{unused}", "-map", "[line]"),
        *("-pix_fmt", "gray", "-f", "rawvideo"),
        allow_stills=True,
    )
    lit = np.frombuffer(raw, np.uint8).reshape(600, 300)[100:500] / 255
    edge = 300 - lit.sum(axis=1)
    straight = np.polyval(np.polyfit(range(400), edge, 1), range(400))
    assert np.abs(edge - straight).max() < 0.9
