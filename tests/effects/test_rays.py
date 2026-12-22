import numpy as np
import pytest
from looks import (
    box,
    frames_match_plain_on_both_sides_of_a_step,
    look_frames,
    made_filter,
)

EDGE = 128
MIDDLE = EDGE // 2
DOT = box(EDGE, 0.45, 0.45, 0.1)


def lit(painted: str = DOT, edge: int = EDGE, **settings) -> np.ndarray:
    return look_frames("rays", edge, "black", frames=1, painted=painted, **settings)[0]


@pytest.mark.parametrize(
    ("x", "y", "away"), [(0, 0.5, (0, 1)), (1, 0.5, (0, -1)), (0.5, -0.4, (1, 0))]
)
def test_rays_point_away_from_x_and_y(x, y, away):
    frame = lit(x=x, y=y, length=0.6, strength=1)[..., 0]
    down, across = away
    assert frame[MIDDLE + 14 * down, MIDDLE + 14 * across] > 20
    assert frame[MIDDLE - 14 * down, MIDDLE - 14 * across] <= 1


def test_a_point_outside_the_frame_is_where_the_rays_come_from():
    frame = lit(x=-0.5, y=0.25, length=0.5, strength=1)[..., 0]
    column = MIDDLE + 30
    ray_row = np.average(np.arange(EDGE), weights=frame[:, column])
    assert (ray_row - MIDDLE) / (column - MIDDLE) == pytest.approx(0.25, abs=0.08)


def test_parts_below_the_threshold_send_no_rays():
    grey = box(EDGE, 0.45, 0.45, 0.1, "0x808080")
    untouched = lit(grey, strength=0)
    assert (lit(grey, threshold=0.6, x=0, strength=1) == untouched).all()
    assert (lit(grey, threshold=0.2, x=0, strength=1) != untouched).any()


def test_rays_reach_the_same_part_of_the_frame_at_two_sizes():
    reaches = []
    for edge in (128, 256):
        dot = box(edge, 0.45, 0.45, 0.1)
        row = lit(dot, edge, x=0, length=0.6, strength=1)[edge // 2, :, 0]
        reaches.append(np.flatnonzero(row > 10)[-1] / edge)
    assert reaches[0] == pytest.approx(reaches[1], abs=0.03)
    assert reaches[0] > 0.7


def test_no_strength_is_no_filter_at_all():
    assert made_filter("rays", 64, 64, strength=0) == "null"


@pytest.mark.parametrize(
    ("setting", "before", "after"),
    [
        ("strength", 0.0, 1.0),
        ("threshold", 0.9, 0.2),
        ("length", 0.0, 0.8),
        ("x", 0.0, 1.0),
        ("y", -0.5, 1.5),
    ],
)
def test_a_key_takes_over_on_its_own_frame(setting, before, after):
    given = {
        "threshold": 0.4,
        "strength": 1,
        "x": 0.2,
        "y": 0.2,
        "painted": box(64, 0.3, 0.3, 0.3),
    }
    frames_match_plain_on_both_sides_of_a_step(
        "rays", setting, before, after, **given | {setting: before}
    )
