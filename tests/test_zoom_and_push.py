import numpy as np
import pytest
from contracts.checks import EDGE, WINDOW_FRAMES, shot_frames, transitioned
from looks import look_frames
from pydantic import ValidationError

from pocketmagpie import transitions
from pocketmagpie.transitions.base import cut_frame

PUSHING = 3


def sharpness(frame):
    return np.abs(np.diff(frame.mean(axis=2), axis=1)).mean()


def test_the_zoom_grows_the_shot_before_towards_the_cut(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    shallow = transitioned("zoom", library, depth=1.5, blur=0)[last]
    deep = transitioned("zoom", library, depth=6, blur=0)[last]
    plain = shot_frames("a")[last]
    assert np.abs(deep - plain).mean() > np.abs(shallow - plain).mean() > 1


def test_zoom_blur_smears_the_picture(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    sharp = transitioned("zoom", library, blur=0)[last]
    smeared = transitioned("zoom", library, blur=1)[last]
    assert sharpness(smeared) < sharpness(sharp) * 0.9


def test_a_push_moves_the_shot_before_to_the_right_and_leaves_the_fill_behind(library):
    frame = transitioned("push", library, angle=0, blur=0, fill="white")[PUSHING]
    assert frame[:, :4].min() > 250
    assert frame[:, -4:].min() < 250


def test_a_push_down_leaves_the_fill_above(library):
    frame = transitioned("push", library, angle=90, blur=0, fill="white")[PUSHING]
    assert frame[:4].min() > 250


def test_a_shorter_travel_leaves_less_of_the_fill(library):
    last = cut_frame(WINDOW_FRAMES) - 1
    half = transitioned("push", library, blur=0, travel=0.5, fill="white")[last]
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


def filled_columns(frame):
    return int((frame[:, :, 0] > 250).all(axis=0).sum())


def test_a_linear_push_moves_at_one_speed_through_the_cut(library):
    frames = transitioned("push", library, blur=0, fill="white", ease="linear")
    here = cut_frame(WINDOW_FRAMES)
    away = [filled_columns(frame) for frame in frames[:here]]
    back = [2 * EDGE - filled_columns(frame) for frame in frames[here:]]
    steps = np.diff(away + back)
    assert away[0] == 0 and back[-1] == 2 * EDGE
    assert steps.max() - steps.min() <= 2


def test_an_ease_shapes_the_move_over_the_whole_window(library):
    here = cut_frame(WINDOW_FRAMES)
    slow_start = transitioned("push", library, blur=0, fill="white", ease="cubic-in")
    even = transitioned("push", library, blur=0, fill="white", ease="linear")
    assert filled_columns(slow_start[here // 2]) < filled_columns(even[here // 2]) - 5
    assert filled_columns(slow_start[-3]) > filled_columns(even[-3]) + 5


@pytest.mark.parametrize("name", ["push", "zoom"])
def test_a_curve_that_has_not_moved_by_the_cut_is_refused(name):
    with pytest.raises(ValidationError, match="middle of the window"):
        transitions.check(name, {"ease": [0.5, -1, 0.5, -1]})


def test_a_zoom_out_shrinks_the_shot_before_and_grows_the_next_from_small(library):
    frames = transitioned("zoom", library, way="out", depth=4, blur=0, fill="white")
    here = cut_frame(WINDOW_FRAMES)
    for frame in (frames[here - 1], frames[here]):
        shown = EDGE - filled_columns(frame)
        assert EDGE / 4 - 2 <= shown <= EDGE / 4 + 2
    assert filled_columns(frames[1]) < filled_columns(frames[here - 1])
    assert filled_columns(frames[-2]) < filled_columns(frames[here])


def test_a_zoom_out_keeps_its_point_still(library):
    frames = transitioned("zoom", library, way="out", x=0, y=0, blur=0, fill="white")
    here = cut_frame(WINDOW_FRAMES)
    corner = frames[here - 1]
    assert corner[:4, :4].max() < 250
    assert corner[-4:, -4:].min() > 250
