import numpy as np
import pytest
from looks import look_frames

from pocketmagpie.layers import film

GREY = 128
FRAMES = 24
EDGE = 128


@pytest.fixture
def flickered(tmp_path):
    def frames(**settings) -> np.ndarray:
        return look_frames("flicker", EDGE, frames=FRAMES, cache=tmp_path, **settings)

    return frames


def test_brightness_changes_on_every_frame_up_and_down(flickered):
    means = flickered(strength=0.5).mean(axis=(1, 2, 3))
    assert np.abs(means - GREY).min() > 3
    assert (means > GREY).any()
    assert (means < GREY).any()


def test_strength_zero_leaves_the_picture_alone(flickered):
    assert (flickered(strength=0) == GREY).all()


def test_a_seed_gives_the_same_flicker_and_another_seed_another(flickered):
    first = flickered(strength=0.5, seed=1)
    assert (first == flickered(strength=0.5, seed=1)).all()
    assert (first != flickered(strength=0.5, seed=2)).any()


def test_dust_darkens_and_is_new_on_each_frame(flickered):
    frames = flickered(strength=0, dust=1)
    assert frames.min() < GREY - 30
    assert frames.max() == GREY
    assert (frames[0] != frames[1]).any()


def test_scratches_lighten_and_stay_for_some_frames(flickered):
    frames = flickered(strength=0, scratches=1)
    assert frames.max() > GREY + 30
    assert frames.min() == GREY
    lit = frames[..., 0] > GREY + 10
    assert (lit[0] & lit[1]).any()
    assert (lit[0] != lit[FRAMES - 1]).any()


@pytest.mark.parametrize("draw", [film.dust_alpha, film.scratch_alpha])
def test_more_dust_or_scratches_only_adds_marks(draw):
    for frame in range(5):
        few, many = (draw(0, amount, frame, (EDGE, EDGE)) > 0 for amount in (0.3, 0.8))
        assert (few <= many).all()
        assert few.sum() < many.sum()
