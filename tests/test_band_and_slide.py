import numpy as np
from contracts.checks import EDGE, WINDOW_FRAMES, decode, source, window_of

from pocketmagpie import mattes, transitions

MIDDLE = WINDOW_FRAMES // 2
DIFFERENT = 20


def band(cache, **settings):
    tool = mattes.MATTES["band"]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    return decode(["-filter_complex", graph])[..., 0]


def joined(name, cache, **settings):
    tool = transitions.TRANSITIONS[name]
    graph = tool.make(window_of(cache), **dict(tool.settings.model_validate(settings)))
    inputs = [*source("a", WINDOW_FRAMES), *source("b", WINDOW_FRAMES)]
    prefix = "[0:v]format=gbrp,fps=30[a];[1:v]format=gbrp,fps=30[b];"
    return decode([*inputs, "-filter_complex", prefix + graph]).astype(float)


def shot(name):
    return decode([*source(name, WINDOW_FRAMES), "-vf", "format=gbrp"]).astype(float)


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
    frames, before, after = joined("slide", library, angle=90), shot("a"), shot("b")
    middle = frames[MIDDLE]
    assert same(middle[-4:], before[MIDDLE][-4:]).all()
    assert not same(middle[:4], before[MIDDLE][:4]).all()
    assert same(frames[-1], after[-1]).all()


def test_a_slide_out_moves_the_shot_before_away_over_the_still_next_one(library):
    frames, before, after = (
        joined("slide", library, angle=0, way="out"),
        shot("a"),
        shot("b"),
    )
    middle = frames[MIDDLE]
    assert same(middle[:, :4], after[MIDDLE][:, :4]).all()
    assert same(frames[0], before[0]).all()
    assert same(frames[-1], after[-1]).all()


def test_blur_changes_only_the_frames_in_the_middle_of_the_slide(library):
    sharp, smeared = (joined("slide", library, angle=0, blur=blur) for blur in (0, 1))
    assert np.abs(smeared[MIDDLE // 2] - sharp[MIDDLE // 2]).mean() > DIFFERENT / 4
    assert np.abs(smeared[[0, -1]] - sharp[[0, -1]]).max() <= 3
