import math
from pathlib import Path

import numpy as np
import pytest
from contracts.checks import (
    EDGE,
    WINDOW_FRAMES,
    decode,
    shot_frames,
    transitioned,
    window_of,
)

from pocketmagpie import mattes
from pocketmagpie.transitions.base import Window, off_the_frame
from pocketmagpie.transitions.slide import SLIDE_SAMPLES, _shifts, _travelled, slide

MIDDLE = WINDOW_FRAMES // 2
DIFFERENT = 20


def band(cache, **settings):
    tool = mattes.MATTES["band"]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0]


def same(one, other):
    return np.abs(one - other).mean(axis=-1) < DIFFERENT


def test_a_band_opens_from_its_line_both_ways(library):
    frames = band(library, angle=90)
    middle = frames[MIDDLE]
    assert middle[EDGE // 2].min() > 127
    assert middle[0].max() < 128 and middle[-1].max() < 128


def test_a_band_starts_from_its_point(library):
    middle = band(library, angle=0, x=0.25)[MIDDLE]
    assert middle[:, EDGE // 4].min() > 127
    assert middle[:, -1].max() < 128


def test_a_slide_in_covers_the_still_shot_before_from_its_side(library):
    middle = transitioned("slide", library, angle=90)[MIDDLE]
    before = shot_frames("a")[MIDDLE]
    assert same(middle[-4:], before[-4:]).all()
    assert not same(middle[:4], before[:4]).all()


def test_a_slide_out_moves_the_shot_before_away_over_the_still_next_one(library):
    middle = transitioned("slide", library, angle=0, way="out")[MIDDLE]
    assert same(middle[:, :4], shot_frames("b")[MIDDLE][:, :4]).all()


def test_a_diagonal_slide_starts_and_ends_off_the_frame(library):
    coming = transitioned("slide", library, angle=45)
    going = transitioned("slide", library, angle=135, way="out")
    assert same(coming[0], shot_frames("a")[0]).all()
    assert same(going[-1], shot_frames("b")[-1]).all()


def test_blur_changes_the_frames_in_the_middle_of_the_slide(library):
    sharp, smeared = (
        transitioned("slide", library, angle=0, blur=blur)[MIDDLE // 2]
        for blur in (0, 1)
    )
    assert np.abs(smeared - sharp).mean() > DIFFERENT / 4


def ffmpeg_value(text, frame):
    return eval(
        text, {"round": round, "min": min, "max": max, "pow": pow, "t": frame / 25}
    )


WINDOW = Window(100, 60, 25, 11, Path("."))


@pytest.mark.parametrize(
    ("angle", "across", "down"),
    [(0, 1, 0), (90, 0, 1), (45, 1, 1), (135, -1, 1), (225, -1, -1), (270, 0, -1)],
)
def test_the_moving_shot_starts_exactly_one_frame_off_along_the_longer_side(
    angle, across, down
):
    assert off_the_frame(angle) == pytest.approx((across, down))


def test_a_shallow_angle_leaves_by_its_side_and_the_other_axis_goes_less_far():
    assert off_the_frame(30) == pytest.approx((1, math.tan(math.radians(30))))
    assert off_the_frame(60) == pytest.approx((math.tan(math.radians(30)), 1))


def test_a_sharp_slide_has_one_sample_and_a_blurred_one_has_seven_spread_evenly():
    assert _shifts(0) == [0]
    assert _shifts(0.6) == pytest.approx([-0.3, -0.2, -0.1, 0, 0.1, 0.2, 0.3])
    assert len(_shifts(1)) == SLIDE_SAMPLES
    assert _shifts(1)[0] == -0.5 and _shifts(1)[-1] == 0.5


@pytest.mark.parametrize(
    ("way", "ease", "at_start", "in_middle", "at_end"),
    [
        ("in", "linear", -1, -0.5, 0),
        ("out", "linear", 0, 0.5, 1),
        ("in", "cubic-out", -1, -0.125, 0),
        ("out", "cubic-out", 0, 0.875, 1),
        ("in", "cubic-in", -1, -0.875, 0),
    ],
)
def test_the_shot_has_travelled_none_half_and_all_of_the_way_at_the_start_middle_and_end(
    way, ease, at_start, in_middle, at_end
):
    travelled = _travelled(WINDOW, ease, 0, way)
    values = [ffmpeg_value(travelled, frame) for frame in (0, 5, 10)]
    assert values == pytest.approx([at_start, in_middle, at_end])


def test_a_smeared_sample_leads_or_lags_in_the_middle_but_not_at_the_ends():
    travelled = _travelled(WINDOW, "linear", 0.3, "out")
    values = [ffmpeg_value(travelled, frame) for frame in (0, 1, 5, 9, 10)]
    assert values == pytest.approx([0, 0.4, 0.8, 1, 1])


def test_a_window_of_one_frame_does_not_divide_by_zero():
    travelled = _travelled(WINDOW._replace(frames=1), "linear", 0, "out")
    assert [ffmpeg_value(travelled, frame) for frame in (0, 1)] == [0, 1]


def test_a_slide_overlays_each_sample_by_the_size_of_the_frame_along_its_angle():
    graph = slide(WINDOW, angle=45, blur=0.6)
    assert graph.count("overlay=") == 7 and graph.endswith("mix=inputs=7")
    assert "[a]split=7[still0][still1]" in graph
    assert "[b]split=7[moving0]" in graph
    assert "overlay=x='100.000000*" in graph and ":y='60.000000*" in graph
    sharp = slide(WINDOW, angle=0, way="out")
    assert sharp.startswith("[b]split=1[still0];[a]split=1[moving0]")
    assert "x='100.000000*" in sharp and "y='0.000000*" in sharp
    assert sharp.endswith("[slid0]null")


def test_a_slide_takes_a_curve_and_never_passes_its_ends(library):
    frames = transitioned("slide", library, angle=0, ease=[0.3, 1.8, 0.5, 1])
    assert same(frames[0], shot_frames("a")[0]).all()
    assert same(frames[-1], shot_frames("b")[-1]).all()
    assert same(frames[-3], shot_frames("b")[-3]).all()
