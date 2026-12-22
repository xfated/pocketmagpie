import numpy as np
import pytest
from looks import made_filter, through_effect

SIDE = 4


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


def lit_clip(frames: int = 30) -> np.ndarray:
    return np.random.default_rng(1).integers(40, 200, (frames, 64, 36, 3), np.uint8)


LAYERS_AFTER = [("gate", {"scale": 0.5}), ("grain", {"amount": 1})]


@pytest.mark.parametrize("layer", LAYERS_AFTER, ids=["gate", "grain"])
@pytest.mark.parametrize("end", [20, 60], ids=["effect ends", "shot ends"])
@pytest.mark.parametrize("smear", [0, 1])
def test_a_layer_after_step_is_on_every_frame(tmp_path, layer, end, smear):
    clip = lit_clip()
    given = {"end": end, "rate": 8, "smear": smear}
    stepped = through_effect("step", clip, **given)
    both = through_effect("step", clip, then=(layer,), cache=tmp_path, **given)
    covered = slice(0, min(end, len(clip)))
    changed = np.abs(both.astype(int) - stepped)[covered].max(axis=(1, 2, 3))
    assert (changed > 3).all()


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
