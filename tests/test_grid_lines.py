import json

import cv2
import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import FPS, RED, STEPS, draft_frames, folder, trip
from typer.testing import CliRunner

from pocketmagpie import joins
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.mattes.boxes import box_edges

__all__ = ["folder", "trip"]

ASPECT = 9 / 16
STEP = 0.033


def two_shots():
    pmag(
        "build",
        json.dumps(
            {
                "clips": [
                    {"clip": RED, "in": 0.5, "until": 0.5},
                    {"clip": STEPS, "in": 0.5, "until": 1.1},
                ]
            }
        ),
    )


def three_shots():
    pmag(
        "build",
        json.dumps(
            {
                "clips": [
                    {"clip": RED, "in": 0.5, "until": 0.5},
                    {"clip": STEPS, "in": 0.5, "until": 1.0},
                    {"clip": RED, "in": 1.5, "until": 1.5},
                ]
            }
        ),
    )


def join(*options, shot=1):
    return pmag("edit", "join", shot, *options)


def said(*args):
    result = CliRunner().invoke(app, [str(each) for each in args])
    assert result.exit_code == 0, result.stderr
    return result.stdout


def lines_of(folder):
    return [
        (use.from_, use.to, use.made_by)
        for use in load_revision(folder).effects
        if use.effect == "grid"
    ]


def layout(pieces, **more):
    return joins.layout(joins.Wanted(pieces, **more), ASPECT)


def covered(found, width=180, height=320):
    canvas = np.zeros((height, width), int)
    for piece in found.pieces:
        left, right = box_edges(piece.box["x"], piece.box["width"], width)
        top, bottom = box_edges(piece.box["y"], piece.box["height"], height)
        canvas[top:bottom, left:right] += 1
    return canvas


@pytest.mark.parametrize(
    ("columns", "aspect", "rows"), [(8, ASPECT, 14), (14, 16 / 9, 8)]
)
def test_columns_alone_give_square_cells(columns, aspect, rows):
    found = joins.layout(joins.Wanted(f"grid:{columns}"), aspect)
    assert found.lined_grid == (columns, rows)
    assert joins.cells_of(str(columns), aspect) == {"columns": columns, "rows": rows}


def test_bricks_cover_the_frame_with_half_bricks_and_a_gap_parts_them():
    whole = layout("bricks:4x9", gap=0)
    parted = layout("bricks:4x9")
    assert len(whole.pieces) == 4 * 9 + 4
    assert np.all(covered(whole) == 1)
    gaps = covered(parted, 1080, 1920) == 0
    assert 0 < gaps.mean() < 0.03
    assert not gaps[0].all() and not gaps[:, 0].all()


def test_bricks_of_one_ring_land_together():
    wanted = joins.Wanted("bricks:5x5", order="rings")
    first, second, *_ = joins.grouped(joins.layout(wanted, ASPECT), wanted)
    assert [each.centre for each in first] == [(0.5, 0.5)]
    assert len(second) > 1


def test_the_loose_rim_is_half_a_cell():
    loose = layout("objects", at=["0.5,0.5"], cells="9x16")
    tight = layout("objects", at=["0.5,0.5"], cells="9x16", loose=0)
    assert (loose.dilate, tight.dilate) == (pytest.approx(0.5 / 16), 0)


@pytest.mark.parametrize(
    ("options", "says"),
    [
        (["--pieces", "strips:3", "--lines"], "these pieces are none"),
        (["--pieces", "grid:30x2", "--together", "20", "--lines"], "at most 24"),
        (["--pieces", "grid:2x2", "--line-colour", "pink"], "--line-colour"),
        (["--pieces", "grid:2x2", "--loose", "0.2"], "only with --cells"),
    ],
)
def test_lines_and_rims_that_cannot_be_drawn_are_refused(folder, options, says):
    two_shots()
    refusal = fails("edit", "join", 1, *options, "--every", 0.1)
    assert says in refusal
    assert "Fix: " in refusal


def test_a_grid_has_lines_unless_they_are_turned_off(folder):
    two_shots()
    options = ["--pieces", "grid:2x2", "--every", 0.1, "--lines-around", 0.1]
    [line] = join(*options, "--dry-run")["lines"]
    assert (line["from"], line["to"]) == (0.1, 0.6)
    assert line["settings"]["columns"], line["settings"]["rows"] == (2, 2)
    assert line["settings"]["outer"] is False
    assert join(*options, "--no-lines", "--dry-run")["lines"] == []
    assert join("--pieces", "strips:2", "--every", 0.1, "--dry-run")["lines"] == []


def test_a_line_is_lighter_over_the_old_and_the_new_picture(folder):
    two_shots()
    options = ["--pieces", "grid:4x4", "--every", STEP]
    join(*options, "--no-lines")
    unlined = draft_frames()
    join(*options, "--replace")
    lined = draft_frames()
    for frame in (2, 20):
        on_line = int(lined[frame, 40, 45, 1]) - int(unlined[frame, 40, 45, 1])
        beside = int(lined[frame, 40, 20, 1]) - int(unlined[frame, 40, 20, 1])
        assert on_line > 25, (frame, on_line, beside)
        assert abs(beside) <= 8, (frame, on_line, beside)


def test_lines_of_neighbouring_joins_are_one_stretch_and_part_again(folder):
    three_shots()
    grid = ["--pieces", "grid:2x2", "--every", 0.1]
    join(*grid)
    join(*grid, shot=2)
    [whole] = lines_of(folder)
    assert whole == (0, 1.3, "join")

    join(*grid, "--replace", shot=2)
    assert lines_of(folder) == [whole]

    join(*grid, "--replace", "--no-lines", shot=2)
    [first_alone] = lines_of(folder)
    assert first_alone == (0, 0.8, "join")

    join(*grid, "--replace", "--no-lines")
    assert lines_of(folder) == []


def test_frozen_other_places_can_be_shown(folder):
    two_shots()
    done = join(
        "--pieces",
        "rows:2",
        "--every",
        0.1,
        "--show",
        f"{RED}@1",
        "--still",
        "--dry-run",
    )
    assert [(each["clip"], each["freeze"]) for each in done["added"]] == [
        (RED, True),
        (RED, True),
    ]


def test_a_ring_of_long_flashes_leads_the_next_shot_and_runs_out(folder):
    two_shots()
    join(
        "--pieces",
        "grid:8",
        "--order",
        "rings",
        "--every",
        STEP,
        "--flash",
        "#0000ff",
        "--flash-seconds",
        0.1,
        "--no-lines",
    )
    frames = draft_frames()
    cut = round(0.5 * FPS)

    def is_blue(number, x, y):
        red, green, blue = frames[number, y, x].astype(int)
        return bool(blue > 200 and red < 60 and green < 60)

    centre, corner = (100, 165), (2, 2)
    assert [is_blue(cut - 7, *centre), is_blue(cut - 4, *centre)] == [True, False]
    assert [is_blue(cut - 1, *corner), is_blue(cut, *corner)] == [False, True]
    assert is_blue(cut + 2, *corner)
    assert not is_blue(cut + 3, *corner)


def test_popped_cells_have_lines_that_replace_takes_out(folder):
    two_shots()
    pop = [
        "edit",
        "pop",
        2,
        "--pieces",
        "objects",
        "--at",
        "0.5,0.5",
        "--cells",
        "8",
        "--every",
        0.1,
    ]
    done = pmag(*pop)
    assert done["lines"][0]["settings"]["rows"] == 14
    assert [each[2] for each in lines_of(folder)] == ["pop"]

    pmag(*pop, "--replace", "--no-lines")

    assert lines_of(folder) == []
    assert [use.effect for use in load_revision(folder).effects] == ["tone"]


def stretches(folder):
    return sorted(
        (use.from_, use.to, use.made_by, use.settings["columns"])
        for use in load_revision(folder).effects
        if use.effect == "grid"
    )


def pop_the_first_shot(grid, *options):
    return pmag("edit", "pop", 1, "--pieces", grid, "--every", 0.1, *options)


@pytest.mark.parametrize("pop_first", [False, True])
def test_a_pop_and_a_join_on_one_shot_draw_each_line_once(folder, pop_first):
    two_shots()
    steps = [
        lambda: pop_the_first_shot("grid:2x1", "--lines-around", 0),
        lambda: join("--pieces", "grid:2x1", "--every", 0.1, "--lines-around", 0.3),
    ]
    for step in steps if pop_first else steps[::-1]:
        step()

    first, second = stretches(folder)

    assert first[1] == second[0]
    assert (first[0], second[1]) == (0, 0.8)


@pytest.mark.parametrize("join_first_cut_first", [False, True])
def test_lines_of_another_grid_end_where_the_later_ones_start(
    folder, join_first_cut_first
):
    three_shots()
    cuts = [(1, "grid:2x2"), (2, "grid:3x1")]
    for shot, grid in cuts if join_first_cut_first else cuts[::-1]:
        join("--pieces", grid, "--every", 0.1, shot=shot)

    first, second = stretches(folder)

    assert (first[3], second[3]) == (2, 3)
    assert first[1] == second[0]
    assert (first[0], second[1]) == (0, 1.3)


@pytest.mark.parametrize(
    "options",
    [
        ["--pieces", "grid:14", "--together", "20"],
        ["--pieces", "objects", "--at", "0.5,0.5", "--cells", "14"],
    ],
)
def test_square_cells_that_need_too_many_rows_are_refused(folder, options):
    two_shots()
    refusal = fails("edit", "join", 1, *options, "--every", 0.1)
    assert "at most 13 columns" in refusal


def test_join_and_pop_say_which_grid_lines_they_write(folder):
    two_shots()
    options = ["--pieces", "grid:2x2", "--every", 0.1]
    assert '"effect": "grid"' in said("edit", "join", 1, *options, "--dry-run")
    assert "Grid lines from" in said("edit", "join", 1, *options)
    assert '"effect": "grid"' in said("edit", "pop", 2, *options, "--dry-run")


def test_a_join_with_a_gap_lands_a_flash_earlier_and_ends_on_the_cut(folder):
    two_shots()
    options = ["--pieces", "bricks:2x2", "--every", 0.1, "--flash", "white"]
    done = join(*options, "--flash-seconds", 0.1, "--dry-run")
    assert done["landings"][-1]["at"] == 0.4
    assert done["added"][0]["to"] == done["cut"] == 0.5
    without = join(*options, "--flash-seconds", 0.1, "--gap", 0, "--dry-run")
    assert without["landings"][-1]["at"] == 0.5
    assert without["added"][0]["to"] == 0.6


def test_landings_at_given_times_stay_there_with_a_gap_and_a_flash(folder):
    two_shots()
    options = ["--pieces", "rows:2", "--gap", 0.01, "--every", "0.2,0.5"]
    assert [
        landing["at"]
        for landing in join(*options, "--flash", "white", "--dry-run")["landings"]
    ] == [0.2, 0.5]


def bricks(*options):
    return join("--pieces", "bricks:2x2", "--every", 0.1, *options, "--dry-run")


def test_the_gaps_between_bricks_are_one_solid_colour_under_the_pieces(folder):
    two_shots()
    under, pieces = bricks("--gap-colour", "black", "--flash", "white")["added"]
    assert under["fill"] == "black" and "flash" not in under
    assert "fill" not in pieces and pieces["flash"]["colour"] == "white"
    first, smaller = (each["matte"]["settings"]["boxes"][0] for each in (under, pieces))
    assert first["lands"] == smaller["lands"]
    assert first["height"] > smaller["height"]


def test_the_old_shot_shows_in_the_gaps_when_asked(folder):
    two_shots()
    [pieces] = bricks("--gap-colour", "none")["added"]
    assert "fill" not in pieces


@pytest.mark.parametrize(("level", "colour"), [(30, "white"), (220, "black")])
def test_gaps_stand_out_from_the_next_shot(
    folder, tmp_path, monkeypatch, level, colour
):
    two_shots()
    picture = tmp_path / "next.png"
    cv2.imwrite(str(picture), np.full((8, 8), level, np.uint8))
    monkeypatch.setattr(joins, "still", lambda *_: picture)
    assert bricks()["added"][0]["fill"] == colour


def test_gaps_take_the_colour_of_the_flash(folder):
    two_shots()
    assert bricks("--flash", "#c8102e")["added"][0]["fill"] == "#c8102e"


def test_a_gap_colour_without_a_gap_is_refused(folder):
    two_shots()
    refused = CliRunner().invoke(
        app, ["edit", "join", "1", "--pieces", "rows:2", "--gap-colour", "black"]
    )
    assert refused.exit_code and "needs a gap" in refused.stderr
