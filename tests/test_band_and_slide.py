import numpy as np
from contracts.checks import (
    EDGE,
    WINDOW_FRAMES,
    decode,
    shot_frames,
    transitioned,
    window_of,
)

from pocketmagpie import mattes

MIDDLE = WINDOW_FRAMES // 2
DIFFERENT = 20


def band(cache, **settings):
    tool = mattes.MATTES["band"]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0]


def same(one, other):
    return np.abs(one - other).mean(axis=-1) < DIFFERENT


def test_a_band_opens_from_its_line_both_ways_and_ends_white(library):
    frames = band(library, angle=90)
    middle = frames[MIDDLE]
    assert middle[EDGE // 2].min() > 127
    assert middle[0].max() < 128 and middle[-1].max() < 128
    assert frames[-1].min() > 127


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
