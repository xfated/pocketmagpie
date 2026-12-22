import numpy as np
import pytest
from graphs import FPS, flat, joined

from pocketmagpie import transitions
from pocketmagpie.transitions.base import Then, Window

LEFT_WHITE = "color=c=black,drawbox=w=iw/2:h=ih:color=white:t=fill"
BLUE = flat("blue")
FRAMES = 12


def faded(tmp_path, before=LEFT_WHITE, **settings):
    return joined(tmp_path, "mix", before, BLUE, **settings)


def turned(frame, first):
    return np.abs(frame - first).mean(axis=(0, 2)) > 60


@pytest.mark.parametrize(("first", "half"), [("light", 0), ("dark", 1)])
def test_the_bright_or_the_dark_parts_turn_first(tmp_path, first, half):
    frames = faded(tmp_path, first=first, soft=0.1)
    sides = np.split(turned(frames[4], frames[0]), 2)
    assert sides[half].all()
    assert not sides[1 - half].any()


@pytest.mark.parametrize("first", ["light", "dark"])
def test_it_still_starts_on_the_shot_before_and_ends_on_the_next(tmp_path, first):
    frames = faded(tmp_path, first=first)
    plain = joined(tmp_path, "cut", LEFT_WHITE, BLUE)
    assert len(frames) == FRAMES
    assert np.abs(frames[0] - plain[0]).max() <= 1
    assert np.abs(frames[-1] - plain[-1]).max() <= 1


def test_soft_makes_each_pixel_turn_over_more_frames(tmp_path):
    part_way = [
        sum(
            5 < frame[80, 10, 2] - frame[80, 10, 0] < 250
            for frame in faded(tmp_path, flat("gray"), first="light", soft=soft)
        )
        for soft in (0.05, 1)
    ]
    assert part_way[0] <= 1
    assert part_way[1] >= 4


def test_the_luma_is_that_of_each_frame_of_a_moving_shot(tmp_path):
    moving = "color=c=black,geq=lum='if(eq(N,6),235,16)':cb=128:cr=128"
    frames = faded(tmp_path, moving, first="light", soft=0.05)
    blue = [frame[..., 2].mean() for frame in frames]
    assert blue[6] > 200
    assert blue[5] < 60


def test_the_default_keeps_the_filter_and_the_saved_settings():
    on = Window(90, 160, FPS, FRAMES, None)
    assert transitions.graph(Then(transition="mix"), on) == (
        "[a][b]blend=all_expr='A*(1-T*30.000000/11)+B*T*30.000000/11+0.5':shortest=1"
    )
    assert transitions.check("mix", {}) == {"ease": "linear"}
    assert transitions.check("mix", {"first": "all", "soft": 0.3}) == {"ease": "linear"}
    assert transitions.check("mix", {"first": "dark"}) == {
        "ease": "linear",
        "first": "dark",
    }
