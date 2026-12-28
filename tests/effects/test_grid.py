import pytest
from looks import look_frames

EDGE = 90
SOLID = {"columns": 3, "rows": 3, "line": 0.05, "colour": "white"}


def frame(**settings):
    return look_frames(
        "grid", EDGE, backdrop="black", frames=1, **{**SOLID, **settings}
    )[0].mean(axis=2)


def test_lines_fall_between_the_cells_and_the_cells_stay_clear():
    lit = frame()
    assert lit[EDGE // 2, EDGE // 3] > 200
    assert lit[EDGE // 2, EDGE // 6] < 5


def test_nothing_is_drawn_at_draw_zero():
    assert frame(draw=0).max() < 5


def test_vertical_lines_draw_downwards_first():
    lit = frame(draw=0.4)
    assert lit[EDGE // 5, EDGE // 3] > 200
    assert lit[EDGE * 4 // 5, EDGE // 3] < 5


def test_an_inset_moves_the_outer_lines_in():
    lit = frame(inset=0.2)
    assert lit[EDGE // 2, 1] < 5
    assert lit[EDGE // 2, EDGE // 5] > 200


def test_opacity_blends_with_the_picture():
    assert 100 < frame(opacity=0.5)[EDGE // 2, EDGE // 3] < 160


def test_a_thin_line_still_shows_on_a_small_frame():
    assert frame(line=0.001, columns=3).max() > 200


def test_a_thin_line_that_falls_between_two_pixels_still_shows():
    lit = frame(line=0.001, columns=4, rows=1)
    lines = [lit[EDGE // 2, round(EDGE * column / 4) - 1 :][:3] for column in (1, 2, 3)]
    assert all(line.max() > 200 for line in lines)


def test_columns_and_rows_can_differ():
    lit = frame(columns=2, rows=5)
    assert lit[EDGE // 2, EDGE // 2] > 200
    assert lit[EDGE // 10, EDGE // 4] < 5


@pytest.mark.parametrize(
    ("draw_from", "lit", "dark"),
    [
        (
            "end",
            [(EDGE * 4 // 5, EDGE // 3), (EDGE // 3, EDGE * 4 // 5)],
            [(EDGE // 5, EDGE // 3), (EDGE // 3, EDGE // 5)],
        ),
        (
            "middle",
            [(EDGE * 2 // 5, EDGE // 3), (EDGE * 3 // 5, EDGE // 3)],
            [(EDGE // 6, EDGE // 3), (EDGE * 5 // 6, EDGE // 3)],
        ),
    ],
)
def test_lines_start_where_draw_from_says(draw_from, lit, dark):
    drawn = frame(draw=0.4, draw_from=draw_from)
    assert all(drawn[point] > 200 for point in lit)
    assert all(drawn[point] < 5 for point in dark)


@pytest.mark.parametrize("draw_from", ["end", "middle"])
def test_the_corners_close_when_lines_drawn_from_the_end_or_middle_are_done(
    draw_from,
):
    lit = frame(inset=0.2, line=0.1, draw_from=draw_from)
    assert lit[EDGE // 5 - 3, EDGE // 5 - 3] > 200
    assert lit[EDGE * 4 // 5 + 3, EDGE * 4 // 5 + 3] > 200


@pytest.mark.parametrize(
    ("draw_order", "first", "second"),
    [
        ("columns-first", (EDGE * 2 // 5, EDGE // 3), (EDGE // 3, EDGE // 6)),
        ("rows-first", (EDGE // 3, EDGE // 6), (EDGE * 2 // 5, EDGE // 3)),
    ],
)
def test_one_kind_of_line_draws_in_the_first_half_and_the_other_in_the_second(
    draw_order, first, second
):
    early = frame(draw=0.4, draw_order=draw_order)
    assert early[first] > 200
    assert early[second] < 5
    late = frame(draw=0.75, draw_order=draw_order)
    assert late[first] > 200
    assert late[second] > 200


def test_an_older_edit_with_a_very_thin_line_still_loads():
    assert frame(line=0.0003).shape[0] > 0


def test_without_the_outer_edge_only_the_lines_between_cells_are_drawn():
    lit = frame(inset=0.2, outer=False)
    assert lit[EDGE // 2, EDGE // 5] < 5
    assert lit[EDGE // 5, EDGE // 2] < 5
    assert lit[EDGE // 2, EDGE * 4 // 5] < 5
    assert lit[EDGE * 4 // 5, EDGE // 2] < 5
    assert lit[EDGE * 2 // 5, EDGE // 5 - 2] < 5
    assert lit[EDGE // 2, EDGE * 2 // 5] > 200
    assert lit[EDGE * 2 // 5, EDGE // 5 + 2] > 200


def test_without_the_outer_edge_a_line_thicker_than_its_cell_is_drawn_whole():
    lit = frame(columns=15, rows=1, line=0.1, outer=False)
    assert lit[EDGE // 2, 2] > 200


def test_without_the_outer_edge_a_single_cell_draws_nothing():
    assert frame(columns=1, rows=1, outer=False).max() < 5
