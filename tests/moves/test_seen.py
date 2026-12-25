import math

import pytest

from pocketmagpie import moves

SHAPE = (400, 200)
FPS = 30


def use(**settings) -> moves.Use:
    return moves.Use(move="frame", settings=moves.check("frame", settings))


def seen(*uses, frames=range(1)):
    return moves.seen(uses, SHAPE, SHAPE, FPS, frames)


def test_a_zoom_shows_the_part_around_its_centre():
    [part] = seen(use(zoom=2, x=0.3, y=0.5))
    assert part == pytest.approx((0.05, 0.25, 0.55, 0.75))


def test_a_turned_view_shows_the_box_around_its_corners():
    [part] = seen(use(zoom=4, rotation=90))
    assert part == pytest.approx((0.4375, 0.25, 0.5625, 0.75))


def test_chained_moves_show_a_part_of_what_the_first_shows():
    [part] = seen(use(zoom=2), use(zoom=2, x=0))
    assert part == pytest.approx((0.125, 0.375, 0.375, 0.625))


def test_a_view_past_the_edge_reaches_beyond_the_picture():
    [part] = seen(use(zoom=2, x=0))
    assert part.left == pytest.approx(-0.25)


def test_each_frame_of_the_shot_has_its_own_part():
    push = use(zoom=[{"at": 0, "value": 1}, {"at": 1, "value": 2}])
    wide, narrow = (
        part.right - part.left for part in seen(push, frames=range(15, 31, 15))
    )
    assert (wide, narrow) == pytest.approx((1 / 1.5, 0.5))


def test_a_shake_is_seen_where_it_moves_the_view():
    shake = moves.Use(move="shake", settings={"amount": 0.1, "seed": 3})
    lefts = [part.left for part in seen(use(zoom=2), shake, frames=range(30))]
    assert math.isclose(min(lefts), max(lefts)) is False
