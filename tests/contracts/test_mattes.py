from pathlib import Path

import numpy as np
import pytest
from pydantic import ValidationError

from contracts import checks
from contracts.checks import EDGE, WINDOW_FRAMES, decode, window_of
from pocketmagpie import mattes
from pocketmagpie.effects.base import Mask, finished_matte, matte_frames
from pocketmagpie.mattes.base import grey_frames, progress
from pocketmagpie.transitions.base import Window

NAMES = list(mattes.MATTES)
NOT_OPENING = {"gate", "text", "subject", "string", "tones", "boxes"}
EXAMPLES = [
    (name, n)
    for name in NAMES
    if name not in NOT_OPENING
    for n in range(len(mattes.MATTES[name].examples))
]


@pytest.mark.parametrize("name", NAMES)
def test_a_matte_is_listed_and_described(name):
    checks.check_listed_and_described("transitions", "mattes", mattes.MATTES, name)


@pytest.mark.parametrize("name", NAMES)
def test_the_examples_of_a_matte_are_valid_and_the_same_after_saving(name, drawn):
    checks.check_examples_are_valid_and_stable(mattes.MATTES[name])


@pytest.mark.parametrize(("name", "number"), EXAMPLES)
def test_a_matte_opens_from_black_to_white(name, number, library):
    tool = mattes.MATTES[name]
    checks.check_matte_opens_from_black_to_white(tool, tool.examples[number], library)


def drawn(name, cache, **settings):
    tool = mattes.MATTES[name]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0].astype(float)


def white_share(frames):
    return (frames > 127).mean(axis=(1, 2))


@pytest.mark.parametrize("name", [each for each in NAMES if each not in NOT_OPENING])
def test_closing_a_matte_runs_its_opening_backwards(name, library):
    example = mattes.MATTES[name].examples[0]
    opening = drawn(name, library, **example)
    closing = drawn(name, library, **example, way="close")
    assert abs(closing - opening[::-1]).max() <= checks.ROUNDING


def test_an_eased_circle_is_smaller_half_way_with_cubic_in(library):
    middle = WINDOW_FRAMES // 2
    slow = drawn("shape", library, ease="cubic-in")
    linear = drawn("shape", library)
    assert white_share(slow)[middle] < white_share(linear)[middle]


@pytest.mark.parametrize(("setting", "frame"), [({"to": 0.5}, -1), ({"from": 0.5}, 0)])
def test_a_wipe_stops_part_way_and_starts_part_way(setting, frame, library):
    share = white_share(drawn("wipe", library, **setting))
    assert share[frame] == pytest.approx(0.5, abs=0.05)


def grey_share(frame):
    return ((frame > 5) & (frame < 250)).mean()


@pytest.mark.parametrize(("setting", "frame"), [("to", -1), ("from", 0)])
def test_tiles_stopped_part_way_leave_tiles_black_or_white(setting, frame, library):
    for example in mattes.MATTES["tiles"].examples:
        frames = drawn("tiles", library, **example, **{setting: 0.5})
        assert grey_share(frames[frame]) == 0


def test_default_timing_leaves_the_progress_expression_as_it_was():
    on = Window(64, 64, 30, 12, Path("."))
    assert progress(on) == "N/11"
    assert progress(on._replace(frames=1)) == "1"


def test_a_matte_that_starts_after_it_stops_is_refused():
    with pytest.raises(ValidationError, match="must not be more than.*Fix: swap them"):
        mattes.MATTES["wipe"].settings.model_validate({"from": 0.6, "to": 0.4})


def celled(box, cache, **mask):
    on = window_of(cache)._replace(frames=1)
    drawn_box = grey_frames(on, f"255*{box}")
    finished = finished_matte(Mask(matte="wipe", **mask), (EDGE, EDGE), 30)
    return decode(["-filter_complex", f"{drawn_box}{finished}"])[0, ..., 0]


QUARTER_OF_THE_TOP_LEFT_CELL = "lt(X,16)*lt(Y,16)"
TWO_BY_TWO = {"columns": 2, "rows": 2}


def test_a_touched_cell_is_whole_and_an_untouched_one_black(library):
    frame = celled(QUARTER_OF_THE_TOP_LEFT_CELL, library, cells=TWO_BY_TWO)
    half = EDGE // 2
    assert frame[:half, :half].min() == 255
    assert frame[half:].max() == 0 and frame[:, half:].max() == 0


@pytest.mark.parametrize(("share", "lit"), [(0.25, 255), (0.3, 0)])
def test_a_cell_is_white_from_its_share_of_white_on(share, lit, library):
    cells = TWO_BY_TWO | {"share": share}
    frame = celled(QUARTER_OF_THE_TOP_LEFT_CELL, library, cells=cells)
    assert frame[0, 0] == lit


def test_open_tiles_fill_every_cell_even_when_all_of_a_cell_is_asked_for(library):
    tiles = {"columns": 4, "rows": 4, "order": "list", "together": 2}
    cells = TWO_BY_TWO | {"share": 1}
    mask = Mask(matte="tiles", settings=tiles, cells=cells)
    drawn = matte_frames(mask, (EDGE, EDGE), 30, 12, library)
    assert decode(["-filter_complex", drawn])[-1, ..., 0].min() == 255


def test_inverting_turns_the_touched_cells_black(library):
    box = QUARTER_OF_THE_TOP_LEFT_CELL
    plain = celled(box, library, cells=TWO_BY_TWO)
    inverted = celled(box, library, cells=TWO_BY_TWO, invert=True)
    assert np.array_equal(inverted, 255 - plain)


def test_cells_that_do_not_divide_the_frame_keep_to_their_edges(library):
    columns, rows = 3, 5
    inside_the_middle_cell = "between(X,24,40)*between(Y,27,37)"
    cells = {"columns": columns, "rows": rows}
    lit_rows, lit_columns = np.nonzero(
        celled(inside_the_middle_cell, library, cells=cells)
    )
    assert abs(lit_columns.min() - EDGE / columns) <= 1
    assert abs(lit_columns.max() + 1 - 2 * EDGE / columns) <= 1
    assert abs(lit_rows.min() - 2 * EDGE / rows) <= 1
    assert abs(lit_rows.max() + 1 - 3 * EDGE / rows) <= 1


def test_soft_with_cells_is_refused():
    with pytest.raises(ValidationError, match="Fix: "):
        Mask(matte="wipe", soft=0.1, cells=TWO_BY_TWO)


def test_a_mask_without_cells_is_saved_as_before():
    assert "cells" not in Mask(matte="wipe").model_dump(mode="json")


def top_left_cell_over_time(covered, hold, cache):
    on = window_of(cache)
    cells = TWO_BY_TWO | {"hold": hold}
    finished = finished_matte(Mask(matte="wipe", cells=cells), (EDGE, EDGE), 30)
    drawn_box = grey_frames(on, f"255*{QUARTER_OF_THE_TOP_LEFT_CELL}*{covered}")
    frames = decode(["-filter_complex", f"{drawn_box}{finished}"])[:, 0, 0, 0]
    return "".join("x" if level > 127 else "." for level in frames)


@pytest.mark.parametrize(
    ("covered", "hold", "lit"),
    [
        ("eq(N,2)", 0.1, "..xxxx......"),
        ("eq(mod(N,4),0)", 0.1, "xxxxxxxxxxxx"),
        ("eq(mod(N,4),0)", 0, "x...x...x..."),
    ],
)
def test_a_cell_stays_white_for_its_hold_after_it_was_last_covered(
    covered, hold, lit, library
):
    assert top_left_cell_over_time(covered, hold, library) == lit


def lit(frame):
    return frame > 127


def test_an_eye_is_a_lens_as_wide_as_the_frame_whose_height_grows(library):
    frames = drawn("shape", library, shape="eye")
    early, later = lit(frames[2]), lit(frames[4])
    for frame in (early, later):
        heights = frame.sum(axis=0)
        assert heights[1] > 0 and heights[-2] > 0
        assert heights[EDGE // 2] > heights[1]
        assert np.array_equal(frame, frame[::-1])
    assert later[:, EDGE // 2].sum() > early[:, EDGE // 2].sum()


def rays_from_the_middle(frame):
    angles = np.radians(np.arange(360))
    radii = np.arange(1, EDGE // 2)
    x = (EDGE / 2 + np.outer(np.sin(angles), radii)).astype(int)
    y = (EDGE / 2 - np.outer(np.cos(angles), radii)).astype(int)
    return lit(frame)[y, x].sum(axis=1)


@pytest.mark.parametrize(("turn", "tip"), [(0, 0), (36, 36), (90, 18)])
def test_a_star_has_five_points_one_up_before_it_is_turned(turn, tip, library):
    reach = rays_from_the_middle(drawn("shape", library, shape="star", turn=turn)[2])
    tips, notches = reach[tip::72], reach[(tip + 36) % 72 :: 72]
    assert tips.min() > 1.7 * notches.max()


def test_a_heart_has_a_notch_above_and_a_point_below(library):
    frame = lit(drawn("shape", library, shape="heart")[4])
    rows, columns = np.nonzero(frame)
    middle = EDGE // 2
    assert frame[:, middle - 6].argmax() < frame[:, middle].argmax()
    lowest = columns[rows == rows.max()]
    assert np.ptp(lowest) <= 2 and abs(lowest.mean() - middle) <= 2
    assert frame[rows.min() + 2].sum() > frame[rows.max() - 2].sum()


@pytest.mark.parametrize("shape", ["box", "eye", "star", "heart"])
def test_a_turned_shape_off_the_middle_starts_black_and_ends_white(shape, library):
    frames = drawn("shape", library, shape=shape, turn=33, x=0.1, y=0.85)
    assert frames[0].max() == 0
    assert frames[-1].min() == 255
    assert not lit(frames[-3]).all()


@pytest.mark.parametrize(
    ("angle", "open_first", "shut_last"),
    [(0, (8, 40), (8, 24)), (270, (8, 24), (8, 40))],
)
def test_a_wipe_round_a_point_turns_like_a_hand_from_the_top(
    angle, open_first, shut_last, library
):
    frames = drawn("wipe", library, around=[0.5, 0.5], angle=angle)
    assert frames[0].max() == 0
    assert frames[-1].min() == 255
    quarter = lit(frames[WINDOW_FRAMES // 4])
    assert quarter[open_first] and not quarter[shut_last]


def test_bands_open_each_from_its_own_middle(library):
    frames = drawn("band", library, count=4)
    half = lit(frames[WINDOW_FRAMES // 2])[:, 0]
    runs = np.diff(np.concatenate(([0], half.astype(int), [0])))
    starts, stops = np.nonzero(runs == 1)[0], np.nonzero(runs == -1)[0]
    assert (starts + stops) / 2 == pytest.approx((np.arange(4) + 0.5) * EDGE / 4, abs=1)
    assert frames[0].max() == 0
    assert frames[-1].min() == 255


def test_many_bands_take_no_point_and_keep_their_count_when_saved():
    with pytest.raises(ValueError, match="x and y.*Fix"):
        mattes.check("band", {"count": 3, "x": 0.2})
    assert mattes.check("band", {"count": 16})["count"] == 16
    assert "count" not in mattes.check("band", {})
    assert "turn" not in mattes.check("shape", {})
    assert "around" not in mattes.check("wipe", {})
