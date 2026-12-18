import numpy as np
from contracts.checks import EDGE, WINDOW_FRAMES, decode, source, window_of
from looks import look_frames

from pocketmagpie import transitions
from pocketmagpie.transitions.base import cut_frame

PUSHING = 3


def joined(name, library, **settings):
    tool = transitions.TRANSITIONS[name]
    graph = tool.make(
        window_of(library), **dict(tool.settings.model_validate(settings))
    )
    inputs = [*source("a", WINDOW_FRAMES), *source("b", WINDOW_FRAMES)]
    prefix = "[0:v]format=gbrp,fps=30[a];[1:v]format=gbrp,fps=30[b];"
    return decode([*inputs, "-filter_complex", prefix + graph]).astype(float)


def shot_before():
    return decode([*source("a", WINDOW_FRAMES), "-vf", "format=gbrp"]).astype(float)


def sharpness(frame):
    return np.abs(np.diff(frame.mean(axis=2), axis=1)).mean()


def test_the_zoom_grows_the_shot_before_towards_the_cut(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    shallow = joined("zoom", library, depth=1.5, blur=0)[last]
    deep = joined("zoom", library, depth=6, blur=0)[last]
    plain = shot_before()[last]
    assert np.abs(deep - plain).mean() > np.abs(shallow - plain).mean() > 1


def test_zoom_blur_smears_the_picture(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    sharp = joined("zoom", library, blur=0)[last]
    smeared = joined("zoom", library, blur=1)[last]
    assert sharpness(smeared) < sharpness(sharp) * 0.9


def test_a_push_moves_the_shot_before_to_the_right_and_leaves_the_fill_behind(library):
    frame = joined("push", library, angle=0, blur=0, fill="white")[PUSHING]
    assert frame[:, :4].min() > 250
    assert frame[:, -4:].min() < 250


def test_a_push_down_leaves_the_fill_above(library):
    frame = joined("push", library, angle=90, blur=0, fill="white")[PUSHING]
    assert frame[:4].min() > 250


def test_a_shorter_travel_leaves_less_of_the_fill(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    half = joined("push", library, blur=0, travel=0.5, fill="white")[last]
    filled = (half[:, :, 0] > 250).all(axis=0).sum()
    assert EDGE * 0.4 < filled < EDGE * 0.6


def test_zoom_blur_without_strength_changes_nothing():
    plain = look_frames("zoom_blur", 64, source="testsrc2", frames=1, strength=0)[0]
    assert (
        np.abs(
            plain - look_frames("blur", 64, source="testsrc2", frames=1, amount=0)[0]
        ).max()
        < 3
    )


def test_zoom_blur_smears_outwards():
    sharp = look_frames(
        "zoom_blur", 64, source="testsrc2", frames=1, strength=1, blur=0
    )[0]
    smeared = look_frames(
        "zoom_blur", 64, source="testsrc2", frames=1, strength=1, blur=1
    )[0]
    assert sharpness(smeared) < sharpness(sharp) * 0.9
