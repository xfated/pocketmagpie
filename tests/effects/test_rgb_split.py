import re

import numpy as np
import pytest
from looks import look_frames, made_filter

SIZES = [64, 128]
OFF_BY_PIXELS = 1.5


def channel_shift(edge: int, channel: int, **settings) -> float:
    plain = look_frames("rgb_split", edge, source="testsrc2", frames=1, amount=0)[0]
    split = look_frames("rgb_split", edge, source="testsrc2", frames=1, **settings)[0]
    row = edge // 2
    best = max(
        range(-edge // 4, edge // 4 + 1),
        key=lambda step: (
            -np.abs(np.roll(plain[row, :, channel], step) - split[row, :, channel])[
                edge // 4 : -edge // 4
            ].sum()
        ),
    )
    return best / edge


@pytest.mark.parametrize("channel, way", [(0, 1), (2, -1)])
def test_red_and_blue_go_opposite_ways(channel, way):
    found = channel_shift(128, channel, amount=0.05, angle=0)
    assert found * way > 0


def test_the_same_part_of_the_frame_at_two_sizes():
    small, large = (channel_shift(edge, 0, amount=0.05) for edge in SIZES)
    assert small == pytest.approx(large, abs=OFF_BY_PIXELS / SIZES[0])
    assert large == pytest.approx(0.025, abs=OFF_BY_PIXELS / SIZES[0])


def test_an_angle_of_90_moves_red_down_and_blue_up_and_green_stays():
    plain = look_frames("rgb_split", 128, source="testsrc2", frames=1, amount=0)[0]
    split = look_frames(
        "rgb_split", 128, source="testsrc2", frames=1, amount=0.05, angle=90
    )[0]
    moved = round(0.05 * 128 / 2)
    assert (split[moved:, :, 0] == plain[:-moved, :, 0]).all()
    assert (split[:-moved, :, 2] == plain[moved:, :, 2]).all()
    assert (split[..., 1] == plain[..., 1]).all()


def test_an_overshooting_ease_keeps_each_option_within_its_own_range():
    keys = [
        {"at": 0, "value": 0},
        {"at": 0.5, "value": 0.05, "ease": [0.3, -2, 0.7, 3]},
    ]
    text = made_filter("rgb_split", 1000, 1000, amount=keys)
    sent = [
        (option, float(value))
        for option, value in re.findall(r" ([rb][hv]) (-?[\d.]+)", text)
    ]
    assert sent
    for option, value in sent:
        way = 1 if option[0] == "r" else -1
        assert 0 <= way * value <= 25.0001 if option[1] == "h" else abs(value) < 1e-3


def test_an_older_edit_with_a_plain_angle_outside_a_turn_still_loads():
    assert look_frames("rgb_split", 64, frames=1, amount=0.02, angle=450).shape[0] == 1
