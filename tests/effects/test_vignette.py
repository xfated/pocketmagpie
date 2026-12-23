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


def test_a_white_vignette_brightens_the_corners():
    frame = lit_frame(128, amount=0.8, colour="white")
    assert frame[0, 0] > frame[64, 64] * (1 + DARKER_BY)


def test_the_size_leaves_the_middle_untouched_and_the_softness_sets_how_far_to_black():
    sharp = lit_frame(128, amount=1, size=0.5, softness=0.1)
    soft = lit_frame(128, amount=1, size=0.5, softness=1)
    assert (sharp[40:88, 40:88] == sharp[64, 64]).all()
    assert sharp[64, 124] < 5 < soft[64, 124]


def test_a_moving_centre_follows_its_keys_and_still_reaches_black_at_the_far_corner():
    keys = [{"at": 0, "value": 0.2}, {"at": 2 / 30, "value": 0.8}]
    first, _, last = look_frames("vignette", 128, amount=1, x=keys).mean(axis=3)
    assert first[64, 26] > first[64, 102] * 1.4
    assert last[64, 102] > last[64, 26] * 1.4
    assert first[-1, -1] < 5
    assert last[-1, 0] < 5


def test_a_still_vignette_is_the_same_as_one_with_keys_that_stay_put():
    stays = [{"at": 0, "value": 0.3}, {"at": 2 / 30, "value": 0.3}]
    still = look_frames("vignette", 128, amount=0.8, size=0.3, colour="#ff3000")
    keyed = look_frames("vignette", 128, amount=0.8, size=stays, colour="#ff3000")
    assert abs(still.astype(int) - keyed).max() <= 1
