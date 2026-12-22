import subprocess
from pathlib import Path

import numpy as np
import pytest
from contracts.checks import EDGE, FPS, WINDOW_FRAMES, shot_frames, transitioned
from looks import look_frames
from pydantic import ValidationError

from pocketmagpie import transitions
from pocketmagpie.tools import find_tool
from pocketmagpie.transitions.base import (
    TRANSITIONS,
    Window,
    cut_frame,
    off_the_frame,
)

PUSHING = 3
UNSEEN_STEP = 10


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


def pushed_picture(width, height, frames, paint="", **settings):
    on = Window(width, height, FPS, frames, Path())
    tool = TRANSITIONS["push"]
    graph = tool.make(on, **dict(tool.settings.model_validate(settings)))
    solid = f"s={width}x{height}:r={FPS}:d={frames / FPS:.6f}"
    held = "format=gbrp,tpad=stop=-1:stop_mode=clone"
    command = [find_tool("ffmpeg"), "-v", "error"]
    command += ["-f", "lavfi", "-i", f"color=red:{solid}"]
    command += ["-f", "lavfi", "-i", f"color=blue:{solid}"]
    command += ["-filter_complex_script", "/dev/stdin", "-frames:v", str(frames)]
    command += ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    script = f"[0:v]{held}[a];[1:v]{paint}{held}[b];{graph}".encode()
    raw = subprocess.run(command, input=script, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(int)


def pushed(width, height, frames, **settings):
    picture = pushed_picture(width, height, frames, **settings)
    return picture[..., 2] > 128, picture.max(axis=3) < 64


@pytest.mark.parametrize("frames", [11, 12])
@pytest.mark.parametrize("ease", [None, "linear", [0.4, 0, 0.2, 1]])
def test_a_push_moves_the_next_shot_in_right_behind_on_every_frame(frames, ease):
    next_shot, gap = pushed(64, 36, frames, blur=0, ease=ease)
    shares = next_shot.mean(axis=(1, 2))
    steps = np.diff(shares)
    assert shares[0] == 0 and shares[-1] == 1
    assert (steps >= 0).all()
    assert (steps[1:-1] > 0).all()
    assert not gap.any()


def test_a_push_whose_ease_overshoots_still_leaves_no_gap():
    _, gap = pushed(64, 36, 12, blur=0, ease=[0.3, -0.6, 0.7, 1.6])
    assert not gap.any()


@pytest.mark.parametrize("blur", [0, 1])
@pytest.mark.parametrize("angle", [0, 1, 30, 89.5, 90, 120, 135, 181, 210, 359])
def test_a_push_at_any_angle_brings_the_next_shot_from_behind_with_no_gap(angle, blur):
    next_shot, gap = pushed(64, 36, 12, angle=angle, blur=blur)
    assert next_shot[0].mean() == 0 and next_shot[-1].mean() == 1
    assert not gap.any()


def test_a_push_at_zero_degrees_brings_the_next_shot_in_from_the_left():
    next_shot, _ = pushed(64, 36, 12, angle=0, blur=0)
    halfway = next_shot[6]
    assert halfway[:, 0].all() and not halfway[:, -1].any()


def test_a_push_at_ninety_degrees_brings_the_next_shot_in_from_the_top():
    next_shot, _ = pushed(64, 36, 12, angle=90, blur=0)
    halfway = next_shot[6]
    assert halfway[0].all() and not halfway[-1].any()


def biggest_jump(frame):
    return max(np.abs(np.diff(frame, axis=axis)).max() for axis in (0, 1))


@pytest.mark.parametrize("angle", [0, 45, 90, 225])
def test_a_blurred_push_shows_no_repeated_edges(angle):
    side = 640 if angle % 90 == 0 else 320
    picture = pushed_picture(side, side, 11, angle=angle, blur=1, ease="linear")
    assert biggest_jump(picture[5]) <= UNSEEN_STEP


@pytest.mark.parametrize("angle", [0, 90])
def test_a_blurred_push_over_a_colour_shows_no_repeated_edges(angle):
    picture = pushed_picture(
        640, 640, 11, angle=angle, blur=1, ease="linear", fill="white"
    )
    assert biggest_jump(picture[4]) <= UNSEEN_STEP


@pytest.mark.parametrize("angle", [0, 30])
def test_the_push_smear_is_as_wide_as_blur_says_and_travels_along_the_angle(angle):
    side = 320
    picture = pushed_picture(side, side, 11, angle=angle, blur=0.2, ease="linear")
    centres = (np.arange(side) + 0.5) / side
    moved = centres[None, :].repeat(side, axis=0)
    down = off_the_frame(angle)[1]
    if down:
        moved = np.minimum(moved, centres[:, None] / down)
    still_there = np.clip((moved - 0.4) / 0.2, 0, 1)
    assert np.abs(picture[5][..., 2] - 255 * (1 - still_there)).max() <= UNSEEN_STEP


def rows_run_on(shade, next_shot, rows):
    step = 255 / rows
    jumps = np.diff(shade, axis=0)[next_shot[1:] & next_shot[:-1]]
    next_row = np.abs(jumps) <= 2 * step
    bottom_to_top = jumps <= -(255 - 3 * step)
    return bool((next_row | bottom_to_top).all())


@pytest.mark.parametrize("angle", [30, 60, 210])
def test_a_diagonal_push_keeps_the_next_shot_whole(angle):
    gradient = "format=gbrp,geq=r='X*255/W':g='Y*255/H':b=255,"
    picture = pushed_picture(64, 36, 12, gradient, angle=angle, blur=0)
    for frame in picture[1:-1]:
        next_shot = frame[..., 2] > 128
        assert rows_run_on(frame[..., 1], next_shot, 36)
        assert rows_run_on(frame[..., 0].T, next_shot.T, 64)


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


@pytest.mark.parametrize(
    "names, others",
    [(("x", "y"), {"blur": 0}), (("blur",), {})],
    ids=["point", "spread"],
)
def test_zoom_blur_follows_its_keys(names, others):
    keys = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]
    settings = {"strength": 1, "frames": 30, "source": "testsrc2", **others}
    moving = look_frames("zoom_blur", 64, **settings, **dict.fromkeys(names, keys))
    for frame, value in [(0, 0), (29, 1)]:
        fixed = look_frames("zoom_blur", 64, **settings, **dict.fromkeys(names, value))
        assert np.abs(moving[frame] - fixed[frame]).max() < 3
    assert np.abs(moving[0] - moving[29]).max() > 30
