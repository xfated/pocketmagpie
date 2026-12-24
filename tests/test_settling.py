import cv2
import numpy as np
import pytest

from pocketmagpie.settling import settle

WIDTH, HEIGHT = 480, 360
PERSON = np.s_[120:240, 200:280]
FAR = np.s_[:180]


def place(near_shift):
    noise = np.random.default_rng(5).integers(8000, 50000, (45, 70), np.uint16)
    wide = cv2.resize(noise, (WIDTH + 80, HEIGHT), interpolation=cv2.INTER_CUBIC)
    picture = wide[:, 40 - near_shift : 40 - near_shift + WIDTH].copy()
    picture[FAR] = wide[FAR][:, 40 : 40 + WIDTH]
    return np.stack([picture] * 3)


@pytest.fixture
def seen():
    shifts = [-6, -4, -2, 3, 5, 7]
    samples = np.stack([place(shift) for shift in shifts])
    covered = np.zeros((len(shifts), HEIGHT, WIDTH), bool)
    still, hidden = place(0), np.zeros((HEIGHT, WIDTH), bool)
    still[:, *PERSON], hidden[PERSON] = 65535, True
    return samples, covered, still, hidden


def off(samples):
    inside = np.s_[:, :, 20:-20, 30:-30]
    return np.abs(samples.astype(float) - place(0))[inside].mean(axis=(1, 2, 3))


def test_near_things_that_moved_more_than_far_ones_come_to_rest(seen):
    samples = seen[0]
    before = off(samples)
    settle(*seen)
    assert (off(samples) < before / 4).all()


def test_a_picture_larger_than_the_one_measured_comes_to_rest_too(seen):
    samples, covered, still, hidden = (
        np.repeat(np.repeat(each, 3, axis=-1), 3, axis=-2) for each in seen
    )
    before = off(samples[..., 1::3, 1::3])
    settle(samples, covered, still, hidden)
    assert (off(samples[..., 1::3, 1::3]) < before / 3).all()


def test_what_covered_a_sample_moves_along_with_it(seen):
    covered = seen[1]
    left, right = 100, 140
    covered[5, 280:320, left:right] = True
    settle(*seen)
    columns = np.nonzero(covered[5, 300])[0]
    assert columns.min() == pytest.approx(left - 7, abs=2)
    assert columns.max() == pytest.approx(right - 1 - 7, abs=2)


def test_someone_in_front_of_a_sample_leaves_no_trace_in_it(seen):
    samples, covered, *_ = seen
    samples[1][:, 200:300, 60:120] = 65535
    covered[1, 195:305, 55:125] = True
    settle(*seen)
    clear = ~covered[1, 20:-20, 30:-30]
    wrong = np.abs(samples[1].astype(float) - place(0))[0, 20:-20, 30:-30][clear]
    assert np.percentile(wrong, 98) < 9000
