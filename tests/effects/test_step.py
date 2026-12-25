import numpy as np
import pytest
from looks import made_filter, through_effect

from pocketmagpie.state import UserError

SIDE = 4
FRAME_WIDE, FRAME_TALL = 320, 128
SQUARE = 32


def counting(frames: int = 30) -> np.ndarray:
    levels = np.arange(frames, dtype=np.uint8) * 8
    return np.repeat(levels, SIDE * SIDE * 3).reshape(frames, SIDE, SIDE, 3)


def shown(clip: np.ndarray) -> list[float]:
    return [frame[0, 0, 0] / 8 for frame in clip.astype(float)]


def steps(rate: int, frames: range) -> list[list[int]]:
    found: dict[int, list[int]] = {}
    for number in frames:
        found.setdefault(number * rate // 30, []).append(number)
    return list(found.values())


def test_eight_from_thirty_holds_the_first_frame_of_each_step():
    out = through_effect("step", counting(), rate=8)
    assert shown(out) == [step[0] for step in steps(8, range(30)) for _ in step]


def test_two_shots_step_together_and_a_shot_that_starts_mid_step_holds_its_first():
    out = through_effect("step", counting(), start=2, first=2, rate=8)
    expected = [step[0] - 2 for step in steps(8, range(2, 32)) for _ in step]
    assert shown(out) == expected[:30]


def test_an_effect_that_starts_mid_step_holds_its_own_first_frame():
    out = through_effect("step", counting(), start=5, rate=8)
    assert shown(out) == [0, 1, 2, 3, 4, 5, 5, 5, 8, 8, 8, 8, 12, 12, 12] + [
        step[0] for step in steps(8, range(15, 30)) for _ in step
    ]


@pytest.mark.parametrize("start", [0, 5])
def test_a_full_smear_is_the_mean_of_the_frames_of_the_step(start):
    out = through_effect("step", counting(), start=start, rate=8, smear=1)
    means = [np.mean(step) for step in steps(8, range(start, 30)) for _ in step]
    assert shown(out) == pytest.approx(list(range(start)) + means, abs=1 / 8)


def test_half_a_smear_is_between_the_held_frame_and_the_mean():
    out = through_effect("step", counting(), rate=6, smear=0.5)
    means = [(s[0] + np.mean(s)) / 2 for s in steps(6, range(30)) for _ in s]
    assert shown(out) == pytest.approx(means, abs=1 / 8)


def test_a_rate_at_the_reels_is_the_shot():
    assert made_filter("step", 64, 64, rate=30) == "null"


@pytest.mark.parametrize("smear", [0, 1])
def test_the_frames_around_the_effect_are_the_shot(smear):
    clip = counting()
    out = through_effect("step", clip, start=10, end=20, rate=6, smear=smear)
    assert (out[:10] == clip[:10]).all() and (out[20:] == clip[20:]).all()
    assert (out[10:20] != clip[10:20]).any()


@pytest.mark.parametrize("smear", [0, 1])
def test_steps_stay_on_the_reels_time_far_into_the_reel(smear):
    out = through_effect(
        "step", counting(8), start=3000, first=3000, rate=4, smear=smear
    )
    expected = []
    for step in steps(4, range(3000, 3008)):
        held = [number - 3000 for number in step]
        expected += [np.mean(held) if smear else held[0]] * len(step)
    assert shown(out) == pytest.approx(expected, abs=1 / 8)


def moving_square(frames: int = 9, speed: int = 24) -> np.ndarray:
    clip = np.full((frames, FRAME_TALL, FRAME_WIDE, 3), 30, np.uint8)
    for number in range(frames):
        left = number * speed
        clip[number, 40 : 40 + SQUARE, left : left + SQUARE] = 230
    checks = (np.indices((32, FRAME_WIDE)) // 3).sum(0) % 2 * 200 + 20
    clip[:, 96:] = checks[None, :, :, None]
    return clip


def brightness_across(frame: np.ndarray) -> np.ndarray:
    return frame[56, :, 0].astype(int) - 30


def test_smooth_leaves_one_streak_where_the_mean_shows_copies():
    clip = moving_square(speed=40, frames=8)
    copies = through_effect("step", clip, start=3, rate=10, smear=1)
    smooth = through_effect("step", clip, start=3, rate=10, smear=1, smooth=True)
    passed = slice(3 * 40 + SQUARE // 2, 5 * 40 + SQUARE // 2)
    assert brightness_across(copies[3])[passed].min() == 0
    assert brightness_across(smooth[3])[passed].min() > 10


def test_a_smooth_still_pattern_stays_as_sharp():
    clip = moving_square()
    mean = through_effect("step", clip, rate=10, smear=1)
    smooth = through_effect("step", clip, rate=10, smear=1, smooth=True)
    assert np.abs(smooth[:, 104:].astype(int) - mean[:, 104:]).max() <= 2


def noisy_still_pattern(levels: float, frames: int = 9) -> np.ndarray:
    tall, wide = 720, 128
    checks = (np.indices((tall, wide)) // 3).sum(0) % 2 * 200 + 20
    noise = np.random.default_rng(0).normal(0, levels, (frames, tall, wide))
    clip = np.clip((checks + noise).round(), 0, 255).astype(np.uint8)
    return np.repeat(clip[..., None], 3, axis=3)


# The frame is tall because the noise floor is met by averaging over a part of the height.
@pytest.mark.parametrize("levels", [2, 4])
def test_noise_on_a_smooth_still_pattern_does_not_count_as_movement(levels):
    clip = noisy_still_pattern(levels)
    mean = through_effect("step", clip, rate=10, smear=1)
    smooth = through_effect("step", clip, rate=10, smear=1, smooth=True)
    assert np.abs(smooth.astype(int) - mean).max() <= 2


def test_a_smooth_step_of_one_frame_has_a_streak_too():
    speed = 24
    clip = moving_square(speed=speed)
    out = through_effect("step", clip, rate=20, smear=1, smooth=True)
    single = [step[0] for step in steps(20, range(8)) if len(step) == 1]
    assert single
    for frame in single:
        lit = np.flatnonzero(brightness_across(out[frame]) > 8)
        assert lit.max() > frame * speed + SQUARE + speed / 2


@pytest.mark.parametrize("start", [3, 5])
def test_a_smooth_effect_leaves_the_frames_around_it(start):
    clip = moving_square(speed=16, frames=16)
    out = through_effect(
        "step", clip, start=start, end=9, rate=10, smear=1, smooth=True
    )
    assert (out[:start] == clip[:start]).all() and (out[9:] == clip[9:]).all()
    for step in steps(10, range(start, 9)):
        assert (out[step] == out[step[0]]).all()
        assert (out[step[0]] != clip[step[0]]).any()


def test_a_smooth_step_shows_only_where_its_own_frames_went():
    out = through_effect("step", moving_square(speed=20), rate=10, smear=1, smooth=True)
    for step in steps(10, range(9)):
        lit = np.flatnonzero(brightness_across(out[step[0]]) > 8)
        assert lit.min() == pytest.approx(step[0] * 20, abs=4)
        assert lit.max() <= step[-1] * 20 + 20 + SQUARE + 4


def test_a_smooth_effect_stays_on_the_reels_time_far_into_the_reel():
    clip = moving_square()
    early = through_effect("step", clip, rate=10, smear=1, smooth=True)
    far = through_effect(
        "step", clip, start=3000, first=3000, rate=10, smear=1, smooth=True
    )
    assert (far == early).all()


def test_a_step_of_one_picture_shown_twice_gets_a_streak_too():
    moving = moving_square(speed=24, frames=6)
    clip = np.repeat(moving, 2, axis=0)
    mean = through_effect("step", clip, rate=15, smear=1)
    smooth = through_effect("step", clip, rate=15, smear=1, smooth=True)
    assert np.abs(brightness_across(smooth[4]) - brightness_across(mean[4])).max() > 20


def test_a_still_last_step_stays_as_sharp_after_a_move():
    clip = moving_square(speed=24, frames=9)
    clip[6:] = clip[6]
    mean = through_effect("step", clip, rate=10, smear=1)
    smooth = through_effect("step", clip, rate=10, smear=1, smooth=True)
    assert np.abs(smooth[6:].astype(int) - mean[6:]).max() <= 2


def test_smooth_without_smear_is_refused():
    with pytest.raises(UserError, match="Fix: "):
        made_filter("step", 64, 64, smooth=True)
