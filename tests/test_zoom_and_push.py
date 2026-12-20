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


# ffmpeg 8.0 and 6.1 round a moved frame's edge column differently, by one column.
EDGE_COLUMN_ROUNDING = 1


def filled_columns(frame):
    return int((frame[:, :, 0] > 250).all(axis=0).sum())


@pytest.mark.parametrize("ease", ["linear", "cubic-in-out", [0.5, 0, 0.5, 1]])
@pytest.mark.parametrize("frames", [4, 5, 8])
def test_an_eased_push_has_moved_fully_on_both_sides_of_the_cut(library, ease, frames):
    shown = transitioned(
        "push", library, frames=frames, blur=0, fill="white", ease=ease
    )
    here = cut_frame(frames)
    assert filled_columns(shown[here - 1]) == EDGE
    assert filled_columns(shown[here]) == EDGE


def test_a_linear_push_moves_at_one_speed_and_a_slow_start_lags_behind(library):
    even = transitioned("push", library, blur=0, fill="white", ease="linear")
    slow_start = transitioned("push", library, blur=0, fill="white", ease="cubic-in")
    here = cut_frame(WINDOW_FRAMES)
    away = [filled_columns(frame) for frame in even[:here]]
    back = [2 * EDGE - filled_columns(frame) for frame in even[here:]]
    assert away[0] == 0 and back[-1] == 2 * EDGE
    for side in (away, back):
        assert np.diff(side).max() - np.diff(side).min() <= 2 + 2 * EDGE_COLUMN_ROUNDING
    assert filled_columns(slow_start[here // 2]) < filled_columns(even[here // 2]) - 5
    assert filled_columns(slow_start[-3]) > filled_columns(even[-3]) + 5


def test_a_push_left_out_speeds_up_into_the_cut_and_slows_after_it(library):
    frames = transitioned("push", library, frames=13, blur=0, fill="white")
    here = cut_frame(13)
    leaving = [filled_columns(frame) for frame in frames[:here]]
    arriving = [filled_columns(frame) for frame in frames[here:]]
    assert leaving == pytest.approx(
        [EDGE * (n / (here - 1)) ** 2 for n in range(here)],
        abs=1.5 + EDGE_COLUMN_ROUNDING,
    )
    assert arriving == pytest.approx(
        [EDGE * (1 - n / (12 - here)) ** 2 for n in range(13 - here)],
        abs=1.5 + EDGE_COLUMN_ROUNDING,
    )


@pytest.mark.parametrize("name", ["push", "zoom"])
@pytest.mark.parametrize("curve", [[0.5, -1, 0.5, -1], [0.5, 2, 0.5, 2]])
def test_a_curve_that_is_not_part_way_at_the_cut_is_refused(name, curve):
    with pytest.raises(ValidationError, match="middle of the window"):
        transitions.check(name, {"ease": curve})


def test_a_curve_that_overshoots_never_goes_past_the_depth(library):
    frames = transitioned(
        "zoom",
        library,
        way="out",
        depth=2,
        blur=0,
        fill="white",
        ease=[0.5, 2, 0.5, -2.2],
    )
    shown = [EDGE - filled_columns(frame) for frame in frames]
    assert min(shown) >= EDGE / 2 - 2


def test_a_zoom_out_shrinks_the_shot_before_and_grows_the_next_from_small(library):
    frames = transitioned("zoom", library, way="out", depth=4, blur=0, fill="white")
    here = cut_frame(WINDOW_FRAMES)
    for frame in (frames[here - 1], frames[here]):
        shown = EDGE - filled_columns(frame)
        assert EDGE / 4 - 2 <= shown <= EDGE / 4 + 2
    assert filled_columns(frames[1]) < filled_columns(frames[here - 1])
    assert filled_columns(frames[-2]) < filled_columns(frames[here])
    into = transitioned("zoom", library, way="in", depth=4, blur=0, fill="white")
    assert filled_columns(into[here - 1]) == filled_columns(into[here]) == 0


def test_a_zoom_out_keeps_its_point_still(library):
    frames = transitioned("zoom", library, way="out", x=0, y=0, blur=0, fill="white")
    here = cut_frame(WINDOW_FRAMES)
    corner = frames[here - 1]
    assert corner[:4, :4].max() < 250
    assert corner[-4:, -4:].min() > 250


def test_zoom_blur_point_follows_its_keys():
    keys = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]
    settings = {"strength": 1, "blur": 0, "frames": 30, "source": "testsrc2"}
    moving = look_frames("zoom_blur", 64, x=keys, y=keys, **settings)
    for frame, point in [(0, 0), (29, 1)]:
        fixed = look_frames("zoom_blur", 64, x=point, y=point, **settings)
        assert np.abs(moving[frame] - fixed[frame]).max() < 3
    assert np.abs(moving[0] - moving[29]).max() > 30


def test_zoom_blur_spread_follows_its_keys():
    keys = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]
    settings = {"strength": 1, "frames": 30, "source": "testsrc2"}
    moving = look_frames("zoom_blur", 64, blur=keys, **settings)
    sharp = look_frames("zoom_blur", 64, blur=0, **settings)
    smeared = look_frames("zoom_blur", 64, blur=1, **settings)
    assert np.abs(moving[0] - sharp[0]).max() < 3
    assert np.abs(moving[29] - smeared[29]).max() < 3
