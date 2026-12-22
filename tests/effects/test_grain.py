import itertools
from functools import partial

import numpy as np
import pytest
from contracts import checks
from looks import look_frames

from pocketmagpie import effects

SIZES = [256, 512]
GRAIN = 0.01
SAME_WITHIN = 0.15
CHANNELS_APART = 5


grain_frames = partial(look_frames, "grain")


def correlation(frame: np.ndarray, apart: int = 1) -> float:
    grain = frame[..., 0] - frame[..., 0].mean()
    return float((grain[:, apart:] * grain[:, :-apart]).mean() / grain.var())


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
        correlation(grain_frames(edge, amount=0.9, size=GRAIN)[0]) for edge in SIZES
    )
    assert small == pytest.approx(large, abs=SAME_WITHIN)


def test_a_grain_is_the_same_part_of_the_shorter_side_in_portrait_and_landscape():
    portrait = grain_frames(100, amount=0.9, size=GRAIN, frames=1, frame_height=400)[0]
    landscape = grain_frames(400, amount=0.9, size=GRAIN, frames=1, frame_height=100)[0]
    assert correlation(portrait) == pytest.approx(
        correlation(landscape), abs=SAME_WITHIN
    )


def test_the_default_grain_is_as_fine_as_film_on_a_1080_line_frame():
    frame = grain_frames(1080, amount=0.9, frames=1)[0]
    assert 0.45 < correlation(frame) < 0.75
    assert abs(correlation(frame, 3)) < 0.1


def test_grain_is_as_strong_at_every_frame_and_grain_size():
    strengths = [
        grain_frames(lines, amount=0.5, frames=1, **size)[0][..., 0].std()
        for lines, size in [(540, {}), (720, {}), (1080, {}), (1080, {"size": 0.0022})]
    ]
    assert all(4 < strength < 9 for strength in strengths)
    assert max(strengths) < min(strengths) * 1.05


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


def test_each_stretch_of_a_shot_starts_with_different_grain():
    starts = [grain_frames(256, amount=0.8, frames=1, first=n)[0] for n in (0, 12, 24)]
    assert all((a != b).any() for a, b in itertools.combinations(starts, 2))
    again = grain_frames(256, amount=0.8, frames=1, first=12)[0]
    assert (again == starts[1]).all()


@pytest.mark.parametrize("colour", [False, True])
def test_grain_does_not_darken_the_picture(colour):
    frames = grain_frames(256, amount=0.9, colour=colour)
    assert abs(frames.mean() - 128) < 1


def test_a_keyed_amount_that_reaches_one_gives_the_full_grain():
    keys = [{"at": 0, "value": 0.3}, {"at": 3 / 30, "value": 1, "ease": "hold"}]
    keyed = grain_frames(128, frames=6, amount=keys)
    full = grain_frames(128, frames=6, amount=1)
    assert (keyed[4:] == full[4:]).all()
    assert (keyed[0] != full[0]).any()
