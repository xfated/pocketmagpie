import cv2
import numpy as np
import pytest
from looks import layer_frames, look_frames

from pocketmagpie.layers import film

GREY = 128
FPS = 30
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


def test_scratches_lighten(flickered):
    frames = flickered(strength=0, scratches=1)
    assert frames.max() > GREY + 8
    assert frames.min() == GREY


def test_a_scratch_stays_where_it_was_on_the_next_frame():
    size = (EDGE * 4, EDGE * 4)
    lit = [film.scratch_alpha(0, 1, frame, size, FPS) > 60 for frame in (3, 4)]
    near = cv2.dilate(lit[1].astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    assert lit[0].sum() > 0
    assert (lit[0] & near).sum() > 0.7 * lit[0].sum()


def test_everything_on_flickers_the_same_in_two_stretches_of_a_shot(tmp_path):
    settings = {"strength": 0.5, "dust": 0.5, "scratches": 0.5, "seed": 3}
    whole = look_frames("flicker", EDGE, frames=8, cache=tmp_path / "a", **settings)
    later = look_frames(
        "flicker", EDGE, frames=3, first=5, cache=tmp_path / "b", **settings
    )
    assert (whole[5:] == later).all()


def test_brightness_still_moves_when_dust_and_scratches_are_on(flickered):
    means = flickered(strength=0.5, dust=0.5, scratches=0.5).mean(axis=(1, 2, 3))
    assert means.std() > 5


def test_dust_and_scratches_differ_with_their_seed_in_one_cache(flickered):
    for mark in ("dust", "scratches"):
        first = flickered(strength=0, seed=1, **{mark: 1})
        assert (first != flickered(strength=0, seed=2, **{mark: 1})).any()


def test_a_layer_is_drawn_for_the_reel_frames_it_is_made_for(tmp_path):
    size = (EDGE, EDGE)
    for name, draw in [("dust", film.dust_alpha), ("scratches", film.scratch_alpha)]:
        made = film.layer(name, draw, 4, [1.0] * 3, 7, size, FPS, tmp_path)
        for number, frame in enumerate(layer_frames(made, size)):
            assert (frame == draw(4, 1.0, 7 + number, size, FPS)).all()


@pytest.mark.parametrize("draw", [film.dust_alpha, film.scratch_alpha])
def test_the_same_ink_per_area_falls_on_a_draft_and_on_4k(draw):
    draft, big = (
        np.mean([draw(0, 1, frame, size, FPS).mean() for frame in range(8)])
        for size in [(540, 960), (2160, 3840)]
    )
    assert draft == pytest.approx(big, rel=0.15)


def test_scratches_are_the_same_at_the_same_second_at_any_frame_rate():
    size = (640, 640)
    for slot in range(film.SCRATCHES):
        for frame in range(75):
            fine = film._scratch_ends(0, slot, 2 * frame, size, 60)
            coarse = film._scratch_ends(0, slot, frame, size, 30)
            assert (fine is None) == (coarse is None)
            if fine:
                assert fine[0] == pytest.approx(coarse[0])
                assert fine[1] == pytest.approx(coarse[1])


@pytest.mark.parametrize("draw", [film.dust_alpha, film.scratch_alpha])
def test_more_dust_or_scratches_only_adds_marks(draw):
    for frame in range(5):
        few, many = (
            draw(0, amount, frame, (EDGE, EDGE), FPS) > 0 for amount in (0.3, 0.8)
        )
        assert (few <= many).all()
        assert few.sum() < many.sum()
