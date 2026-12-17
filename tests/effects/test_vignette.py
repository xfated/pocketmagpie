import numpy as np
import pytest
from looks import look_frames

SIZES = [64, 128]
DARKER_BY = 0.15
SAME_WITHIN = 0.05


def lit_frame(edge: int, **settings) -> np.ndarray:
    return look_frames("vignette", edge, frames=1, **settings)[0].mean(axis=2)


def corner_share(edge: int, **settings) -> float:
    frame = lit_frame(edge, **settings)
    return frame[0, 0] / frame[edge // 2, edge // 2]


@pytest.mark.parametrize("edge", SIZES)
def test_corners_are_darker_than_the_centre(edge):
    assert corner_share(edge, amount=0.8) < 1 - DARKER_BY


def test_two_sizes_darken_by_the_same_amount():
    small, large = (corner_share(edge, amount=0.8) for edge in SIZES)
    assert small == pytest.approx(large, abs=SAME_WITHIN)


def test_the_centre_follows_x_and_y():
    frame = lit_frame(128, amount=0.9, x=0.2, y=0.2)
    assert frame[26, 26] > frame[-1, -1] * (1 + DARKER_BY)


@pytest.mark.parametrize("x, y", [(0.5, 0.5), (0.1, 0.1), (0.9, 0.3)])
def test_no_amount_leaves_the_picture_unchanged(x, y):
    frame = look_frames("vignette", 64, frames=1, amount=0, x=x, y=y)[0]
    assert (frame == look_frames("vignette", 64, frames=1, amount=0)[0]).all()
    assert frame.min() == frame.max()


def test_an_off_centre_vignette_leaves_no_black_region():
    frame = lit_frame(128, amount=0.8, x=0.1, y=0.1)
    assert frame[-1, -1] > frame[64, 64] * 0.1
    assert (frame < 5).mean() < 0.02
