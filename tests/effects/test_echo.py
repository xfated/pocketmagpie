from itertools import pairwise

import numpy as np
import pytest
from looks import made_filter, through_effect
from pydantic import ValidationError

from pocketmagpie import effects

GAP = 4 / 30
SIDE = 8


def moving_dot(frames: int = 30) -> np.ndarray:
    clip = np.zeros((frames, SIDE, 30 * SIDE, 3), np.uint8)
    for number in range(frames):
        clip[number, :, number * SIDE : (number + 1) * SIDE] = 200
    return clip


def dots(frame: np.ndarray) -> list[tuple[int, int]]:
    levels = frame[0, SIDE // 2 :: SIDE, 0]
    return [(int(at), int(levels[at])) for at in np.flatnonzero(levels)]


def test_each_copy_is_a_gap_older_and_fainter():
    out = through_effect("echo", moving_dot(), count=3, gap=GAP, decay=0.5)
    at, levels = zip(*dots(out[20]))
    assert at == (8, 12, 16, 20)
    assert levels[3] == pytest.approx(200 / 1.875, abs=2)
    assert [new / old for old, new in pairwise(levels)] == pytest.approx(
        [2, 2, 2], abs=0.15
    )


def test_the_first_frame_of_the_effect_and_of_the_shot_is_not_darker():
    clip = moving_dot()
    for start in (0, 10):
        out = through_effect("echo", clip, start=start, count=3, gap=GAP)
        assert np.abs(out[start].astype(int) - clip[start]).max() <= 1
        assert (out[:start] == clip[:start]).all()
        assert dots(out[start + 4])[0][0] == start


def test_a_shot_that_starts_late_on_the_reel_counts_from_itself():
    clip = moving_dot()
    out = through_effect("echo", clip, start=100, first=100, count=1, gap=GAP)
    assert [at for at, _ in dots(out[0])] == [0]
    assert [at for at, _ in dots(out[10])] == [6, 10]


def test_lighten_keeps_the_newest_bright_and_the_trail_fading():
    out = through_effect(
        "echo", moving_dot(), count=2, gap=GAP, decay=0.5, join="lighten"
    )
    assert dots(out[20]) == [(12, 50), (16, 100), (20, 200)]


def test_darken_trails_dark_things():
    out = through_effect(
        "echo", 255 - moving_dot(), count=1, gap=GAP, decay=0.5, join="darken"
    )
    assert out[20][0, 16 * SIDE + 4, 0] == pytest.approx(155, abs=1)
    assert out[20][0, 20 * SIDE + 4, 0] == 55


def test_strength_keys_fade_the_trail_in_on_their_frames():
    keys = [{"at": 0.5, "value": 0}, {"at": 0.5 + 1 / 30, "value": 1, "ease": "hold"}]
    out = through_effect(
        "echo", moving_dot(), count=1, gap=GAP, join="lighten", strength=keys
    )
    assert [len(dots(out[n])) for n in (14, 15, 16, 17)] == [1, 1, 2, 2]


@pytest.mark.parametrize("settings", [{"strength": 0}, {"decay": 0}])
def test_nothing_to_show_changes_nothing(settings):
    assert made_filter("echo", 64, 64, **settings) == "null"


def test_trails_that_hold_too_many_frames_are_refused():
    with pytest.raises(ValidationError, match="1 second"):
        effects.check("echo", {"count": 8, "gap": 0.5})


def test_the_trail_stays_to_the_last_frame_of_the_effect_and_no_longer():
    clip = moving_dot()
    out = through_effect("echo", clip, start=10, end=20, count=1, gap=GAP)
    assert [len(dots(out[n])) for n in (11, 18, 19)] == [2, 2, 2]
    assert (out[:10] == clip[:10]).all() and (out[20:] == clip[20:]).all()
