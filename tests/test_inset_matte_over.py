import json

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import BLUE, GREEN, box, draft_frames, folder, shots, trip
from typer.testing import CliRunner

from pocketmagpie.cli import app

__all__ = ["folder", "trip"]

AT = 12
BLEED = 0.05
EDGES = (0.2, 0.5, 0.8)
TOP, BOTTOM = 0.2, 0.8
LINE = {"line": "level", "rest": 0.5, "x": 0.5, "y": 0.62, "round": 0}


def cell(left, right, **more):
    wide = right - left + BLEED
    return {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box((left + right) / 2, (TOP + BOTTOM) / 2, wide, BOTTOM - TOP),
        "matte": {"matte": "string", "settings": LINE},
        "matte_over": "frame",
    } | more


def cells(**more):
    left, middle, right = EDGES
    return shots(cell(left, middle, **more), cell(middle, right, **more))


def rendered(plan):
    pmag("build", json.dumps(plan))
    return draft_frames()


def greenness(pixels):
    values = np.asarray(pixels, int)
    return (values[..., 1] > 80) & (values[..., 0] < 80) & (values[..., 2] < 80)


def white(pixels):
    return (np.asarray(pixels, int) > 180).all(axis=-1)


def line_at(width, height):
    x = (np.arange(width) + 0.5) / width
    bent = np.where(x < 0.5, x / 0.5, (1 - x) / 0.5)
    return height * (0.5 + 0.12 * bent)


def columns_of_the_cells(width):
    left, _, right = EDGES
    return np.arange(
        int((left - BLEED / 2) * width) + 2, int((right + BLEED / 2) * width) - 2
    )


def test_the_cells_of_a_grid_share_one_line_over_the_whole_frame(folder):
    shown = greenness(rendered(cells())[AT])
    height, width = shown.shape
    line = line_at(width, height)
    bottom = int(BOTTOM * height) - 2
    for column in columns_of_the_cells(width):
        [rows] = np.nonzero(shown[:bottom, column])
        assert abs(rows.min() - line[column]) <= 2, column
        assert shown[rows.min() + 2 : bottom, column].all(), column


def test_the_outline_follows_the_line_with_one_width_and_not_the_box(folder):
    frame = rendered(cells(outline={"width": 0.02}))[AT]
    height, width = frame.shape[:2]
    line = line_at(width, height)
    lined = white(frame)
    for column in columns_of_the_cells(width):
        [rows] = np.nonzero(lined[:, column])
        assert abs(len(rows) - 0.02 * height) <= 2, column
        assert abs(rows.mean() + 0.5 - line[column]) <= 2, column


@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"matte": None}, "needs a matte"),
        ({"window": True}, "leave out window"),
        (
            {
                "clip": BLUE,
                "matte": {
                    "matte": "subject",
                    "settings": {"pieces": [{"at": [0.5, 0.5], "lands": 0.3}]},
                },
            },
            "cut from the inset's own clip",
        ),
        ({"box": box(0.9, 0.5, 0.4, 0.5)}, "outside the frame"),
        ({"box": box(0.5, 0.5, 0.4, 0.5) | {"scale": 3}}, "outside the frame"),
    ]
    + [
        (
            {
                "box": box(0.5, 0.5, 0.4, 0.5)
                | {name: [{"at": 0.2, "value": 0.5}, {"at": 0.8, "value": 0.6}]}
            },
            f"keys of {name} are not allowed with matte_over frame",
        )
        for name in ("x", "y", "scale", "rotation")
    ],
)
def test_a_matte_over_the_frame_that_cannot_be_drawn_is_refused(folder, more, says):
    refusal = fails("build", json.dumps(shots(cell(0.3, 0.6) | more)))
    assert says in refusal
    assert "Fix: " in refusal


def test_opacity_keys_are_allowed_and_it_comes_back_from_what_build_prints(folder):
    faded = box(0.5, 0.5, 0.4, 0.5) | {
        "opacity": [{"at": 0.2, "value": 0}, {"at": 0.8, "value": 1}]
    }
    built = pmag("build", json.dumps(shots(cell(0.3, 0.6, box=faded))))
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["matte_over"] == "frame"
    assert pmag("build", printed)["revision"] == built["revision"]
