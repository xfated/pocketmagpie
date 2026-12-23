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


SHOWN_FRAMES = range(7, 23)
OVER_EACH_SHOT = (range(7, 15), range(15, 23))
ABOVE_THE_LINE = {"matte": "string", "settings": LINE, "invert": True}


def keys(start, end):
    return [{"at": 0.2, "value": start}, {"at": 0.8, "value": end}]


def sliding(where, **more):
    return shots(cell(0.3, 0.6, box=where, matte=ABOVE_THE_LINE, **more))


def half_green_over_any_backdrop(pixels):
    return np.asarray(pixels, int)[..., 1] > 55


def top_and_bottom_rows(frame, column):
    [rows] = np.nonzero(half_green_over_any_backdrop(frame)[:, column])
    return rows.min(), rows.max()


def assert_ends_on_the_line(frame, columns):
    height, width = frame.shape[:2]
    line = line_at(width, height)
    for column in columns:
        assert abs(top_and_bottom_rows(frame, column)[1] + 1 - line[column]) <= 2


@pytest.mark.parametrize("shadow", [None, {}])
def test_a_box_slides_up_over_a_cut_while_the_line_stays_to_the_pixel(folder, shadow):
    frames = rendered(sliding(box(0.5, keys(0.5, 0.3), 1, 0.7), shadow=shadow))
    height, width = frames.shape[1:3]
    columns = range(8, width - 8, 13)
    for column in columns:
        for shot in OVER_EACH_SHOT:
            bottoms = [top_and_bottom_rows(frames[n], column)[1] for n in shot]
            assert len(set(bottoms)) == 1, (column, bottoms)
        tops = [top_and_bottom_rows(frames[n], column)[0] for n in SHOWN_FRAMES]
        assert list(tops) == sorted(tops, reverse=True)
        assert tops[0] - tops[-1] > 0.12 * height
    assert_ends_on_the_line(frames[SHOWN_FRAMES[-1]], columns)


def test_a_box_slides_out_of_the_frame_and_the_matte_is_not_pushed_back(folder):
    frames = rendered(sliding(box(0.5, keys(0.5, -0.6), 1, 1)))
    height, width = frames.shape[1:3]
    column = width // 4
    for number in SHOWN_FRAMES:
        moved = (number / 30 - 0.2) / 0.6
        lower_edge_of_the_box = (1 - 1.1 * moved) * height
        shown = greenness(frames[number])[:, column]
        ends = min(line_at(width, height)[column], lower_edge_of_the_box)
        assert abs(shown.sum() - max(0, ends)) <= 3, number


@pytest.mark.parametrize("x", [0.9, keys(0.5, 1.1)])
def test_a_box_partly_outside_the_frame_shows_the_matte_where_it_is(folder, x):
    frame = rendered(sliding(box(x, 0.5, 0.6, 1)))[AT + 6]
    width = frame.shape[1]
    assert_ends_on_the_line(frame, range(width - 25, width - 3, 7))
    assert not greenness(frame)[:, : int(0.15 * width)].any()


def test_the_outline_of_a_sliding_box_stays_on_the_line(folder):
    plan = sliding(box(0.5, keys(0.5, 0.35), 1, 0.7), outline={"width": 0.02})
    frames = rendered(plan)
    height, width = frames.shape[1:3]
    for column in range(8, width - 8, 17):
        for shot in OVER_EACH_SHOT:
            rows = [np.nonzero(white(frames[n])[:, column])[0] for n in shot]
            assert len({tuple(each) for each in rows}) == 1, column
        assert abs(len(rows[0]) - 0.02 * height) <= 2
        assert abs(rows[0].mean() + 0.5 - line_at(width, height)[column]) <= 2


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
        ({"box": box(0.5, 0.5, 0.4, 0.5) | {"rotation": 10}}, "rotation"),
        ({"box": box(0.5, 0.5, 0.4, 0.5) | {"motion_blur": 0.5}}, "motion_blur"),
    ]
    + [
        (
            {"box": box(0.5, 0.5, 0.4, 0.5) | {name: keys(0.5, 0.6)}},
            f"keys of {name} are not allowed with matte_over frame",
        )
        for name in ("scale", "rotation")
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
