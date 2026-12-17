import numpy as np
import pytest
from contracts import checks
from looks import look_frames

from pocketmagpie import effects

SIZES = [256, 512]
GRAIN = 0.01
SAME_WITHIN = 0.15
CHANNELS_APART = 5


def grain_frames(edge: int, **settings) -> np.ndarray:
    return look_frames("grain", edge, **settings)


def neighbour_correlation(frame: np.ndarray) -> float:
    grain = frame[..., 0] - frame[..., 0].mean()
    return float((grain[:, 1:] * grain[:, :-1]).mean() / grain.var())


def test_grain_changes_every_frame():
    first, second, _ = grain_frames(256, amount=0.8, size=GRAIN)
    assert np.abs(first - second).mean() > 1


def test_a_seed_gives_the_same_grain_and_another_seed_another():
    same = grain_frames(256, amount=0.8, seed=3)
    assert (same == grain_frames(256, amount=0.8, seed=3)).all()
    assert (same != grain_frames(256, amount=0.8, seed=4)).any()


def test_more_amount_is_more_grain():
    strong = grain_frames(256, amount=0.9, size=GRAIN)[0].std()
    assert strong > grain_frames(256, amount=0.1, size=GRAIN)[0].std()


def test_a_grain_is_the_same_part_of_the_frame_at_two_sizes():
    small, large = (
        neighbour_correlation(grain_frames(edge, amount=0.9, size=GRAIN)[0])
        for edge in SIZES
    )
    assert small == pytest.approx(large, abs=SAME_WITHIN)


def test_colour_grain_differs_between_channels_and_grey_grain_does_not():
    grey = grain_frames(256, amount=0.9, colour=False)[0]
    coloured = grain_frames(256, amount=0.9, colour=True)[0]
    assert np.abs(grey[..., 0] - grey[..., 1]).max() < CHANNELS_APART
    assert np.abs(coloured[..., 0] - coloured[..., 1]).max() > CHANNELS_APART


def test_every_covered_frame_has_grain(library):
    tool = effects.EFFECTS["grain"]
    on = checks.effect_canvas(library)
    settings = checks.settings_of(tool, {"amount": 0.9})
    changed = checks.run_effect(tool.make(on, **settings))
    plain = checks.run_effect("null")
    for frame in effects.covered_frames(on):
        assert np.abs(changed[frame] - plain[frame]).max() > checks.ROUNDING
