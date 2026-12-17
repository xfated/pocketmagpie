import numpy as np
import pytest
from looks import look_frames

EDGE = 64
FRAMES = 30
SEEDS = range(10)
ABOUT = 0.35


def frames_of(first: int = 0, frames: int = FRAMES, **settings) -> np.ndarray:
    return look_frames(
        "glitch", EDGE, source="testsrc2", frames=frames, first=first, **settings
    )


def glitched(first: int = 0, frames: int = FRAMES, **settings) -> list[bool]:
    plain = frames_of(first, frames, rate=0.1, amount=0)
    changed = frames_of(first, frames, **settings) != plain
    return list(changed.any(axis=(1, 2, 3)))


@pytest.mark.parametrize("rate", [5, 15])
def test_about_rate_frames_in_a_second_are_glitched(rate):
    counts = [sum(glitched(rate=rate, seed=seed)) for seed in SEEDS]
    assert np.mean(counts) == pytest.approx(rate, rel=ABOUT)


def test_the_same_settings_give_the_same_frames_and_another_seed_others():
    first = frames_of(rate=15, seed=3)
    assert (first == frames_of(rate=15, seed=3)).all()
    assert glitched(rate=15, seed=3) != glitched(rate=15, seed=4)


def test_shots_at_other_reel_frames_glitch_on_other_frames():
    early = glitched(0, 15, rate=15, seed=3)
    late = glitched(15, 15, rate=15, seed=3)
    assert early != late
    assert late == glitched(15, 15, rate=15, seed=3)


def test_a_shot_starting_later_glitches_as_the_whole_effect_does_there():
    whole = glitched(rate=15, seed=3)
    assert glitched(10, 20, rate=15, seed=3) == whole[10:]


def test_a_glitch_swaps_two_strips_of_amount_and_splits_red_and_blue():
    plain = frames_of(rate=0.1, amount=0)[5]
    out = frames_of(rate=30, strips=1, amount=0.25, seed=1)[5]
    green_rows = np.where((out[..., 1] != plain[..., 1]).any(axis=1))[0]
    strip = EDGE // 4
    assert 0 < len(set(green_rows // strip)) <= 2
    outside = np.ones(EDGE, bool)
    outside[np.isin(np.arange(EDGE) // strip, green_rows // strip)] = False
    for channel in (0, 2):
        assert (out[outside][..., channel] != plain[outside][..., channel]).any()
