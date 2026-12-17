import numpy as np
import pytest
from looks import look_frames

EDGE = 64
GREY = 128
RED = (255, 0, 0)


def first_frame(**settings) -> np.ndarray:
    return look_frames("flat", EDGE, frames=1, **settings)[0]


def test_by_default_one_colour_fills_the_frame():
    frame = first_frame(colour="#ff0000")
    assert (frame == RED).all()


def test_a_box_leaves_the_rest_of_the_video():
    frame = first_frame(colour="#ff0000", x=0.25, y=0.5, width=0.5, height=1)
    assert (frame[:, : EDGE // 2 - 1] == RED).all()
    assert (frame[:, EDGE // 2 + 1 :] == GREY).all()


def test_opacity_mixes_the_colour_with_the_video():
    frame = first_frame(colour="#ff0000", opacity=0.5)
    assert frame[0, 0] == pytest.approx([(255 + GREY) / 2, GREY / 2, GREY / 2], abs=1)


def test_no_opacity_leaves_the_picture_unchanged():
    assert (first_frame(opacity=0) == GREY).all()


def test_two_sizes_cover_the_same_part():
    shares = [
        (
            look_frames("flat", edge, frames=1, colour="white", width=0.5, height=1)[0][
                :, :, 0
            ]
            == 255
        ).mean()
        for edge in (EDGE, 2 * EDGE)
    ]
    assert shares[0] == pytest.approx(shares[1], abs=0.03)
