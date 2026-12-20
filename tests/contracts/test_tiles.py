import numpy as np
import pytest
from pydantic import ValidationError

from contracts.checks import EDGE, WINDOW_FRAMES, decode, window_of
from pocketmagpie import mattes


def opened(cache, **settings):
    tool = mattes.MATTES["tiles"]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0]


def white_share(frames):
    return (frames > 127).mean(axis=(1, 2))


def test_rows_open_in_reading_order(library):
    frames = opened(library, columns=2, rows=2, order="rows", stagger=0.9)
    half = WINDOW_FRAMES // 2
    top_left, bottom_right = frames[half, 1, 1], frames[half, EDGE - 2, EDGE - 2]
    assert top_left >= bottom_right


def test_another_seed_opens_the_tiles_in_another_order(library):
    one, other = (opened(library, seed=seed, stagger=0.9) for seed in (0, 1))
    assert not np.array_equal(one, other)


def test_the_same_seed_opens_the_same_way(library):
    assert np.array_equal(opened(library, seed=3), opened(library, seed=3))


def test_no_stagger_opens_every_tile_together(library):
    frames = opened(library, stagger=0)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid.min() == mid.max()


def test_tiles_are_whole_cells(library):
    frames = opened(library, columns=2, rows=1, order="columns", stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert len(np.unique(mid[:, : EDGE // 2 - 1])) == 1


def test_spiral_opens_the_centre_before_the_corners(library):
    frames = opened(library, columns=3, rows=3, order="spiral", stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[EDGE // 2, EDGE // 2] > mid[-2, -2]


def test_from_opens_the_tile_at_the_point_first(library):
    frames = opened(library, columns=3, rows=3, order="from", x=0.9, y=0.1, stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[1, EDGE - 2] > mid[EDGE - 2, 1]


def test_columns_and_rows_can_differ(library):
    frames = opened(library, columns=3, rows=1, order="columns", stagger=0.9)
    mid = frames[WINDOW_FRAMES // 2]
    assert mid[1, 1] >= mid[1, EDGE // 2] >= mid[1, EDGE - 2]


def test_a_seed_too_big_to_draw_is_refused():
    with pytest.raises(ValidationError):
        mattes.MATTES["tiles"].settings.model_validate({"seed": 10**400})
