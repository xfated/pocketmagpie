import numpy as np
import pytest
from looks import look_frames

from pocketmagpie.state import UserError

EDGE = 64
MIDDLE = EDGE // 2
GREY = 128
RED = (255, 0, 0)


@pytest.fixture
def first_frame(tmp_path):
    def drawn(
        edge: int = EDGE, frame_height: int | None = None, **settings
    ) -> np.ndarray:
        return look_frames(
            "shape",
            edge,
            frames=1,
            frame_height=frame_height,
            cache=tmp_path,
            colour="#ff0000",
            **settings,
        )[0]

    return drawn


def is_red(pixel: np.ndarray) -> bool:
    return bool((np.abs(pixel - RED) <= 2).all())


def is_grey(pixel: np.ndarray) -> bool:
    return bool((np.abs(pixel - GREY) <= 2).all())


def test_an_ellipse_leaves_the_corners_of_its_box(first_frame):
    frame = first_frame(shape="ellipse", width=1, height=1)
    assert is_red(frame[MIDDLE, MIDDLE])
    assert is_red(frame[MIDDLE, 1])
    assert is_grey(frame[2, 2])


def test_a_circle_stays_round_on_a_wide_frame(first_frame):
    frame = first_frame(
        edge=2 * EDGE, frame_height=EDGE, shape="ellipse", width=1, height=1
    )
    red_columns = np.flatnonzero((np.abs(frame[MIDDLE] - RED) <= 2).all(axis=1))
    assert len(red_columns) == pytest.approx(EDGE, abs=2)


def test_a_line_leaves_the_middle_showing_the_video(first_frame):
    frame = first_frame(shape="ellipse", width=0.8, height=0.8, fill=False, line=0.1)
    assert is_grey(frame[MIDDLE, MIDDLE])
    assert is_red(frame[MIDDLE, round(EDGE * 0.13)])


def test_a_thin_ellipse_has_the_same_line_at_its_ends_and_its_sides(first_frame):
    frame = first_frame(shape="ellipse", width=0.9, height=0.3, fill=False, line=0.08)
    reds = (np.abs(frame - RED) <= 40).all(axis=2)
    end = int(reds[MIDDLE, :MIDDLE].sum())
    side = int(reds[:MIDDLE, MIDDLE].sum())
    assert end == pytest.approx(side, abs=1)


def test_an_ellipse_is_solid_where_its_centre_is_a_pixel_centre(first_frame):
    centre = (MIDDLE + 0.5) / EDGE
    frame = first_frame(shape="ellipse", x=centre, y=centre, width=0.5, height=0.3)
    assert is_red(frame[MIDDLE, MIDDLE])


def test_a_turn_moves_the_corners_of_a_box(first_frame):
    reach = MIDDLE + round(EDGE * 0.3)
    assert is_grey(first_frame(width=0.5, height=0.5)[MIDDLE, reach])
    assert is_red(first_frame(width=0.5, height=0.5, rotation=45)[MIDDLE, reach])


def test_round_corners_cut_the_corners_of_a_box(first_frame):
    sharp = first_frame(width=1, height=1)
    rounded = first_frame(width=1, height=1, corner=0.25)
    assert is_red(sharp[1, 1]) and is_grey(rounded[1, 1])
    assert is_red(rounded[1, MIDDLE])


def test_an_anchor_on_the_left_grows_the_box_to_the_right(first_frame):
    frame = first_frame(x=0.25, anchor="left", width=0.5, height=1)
    assert is_grey(frame[MIDDLE, EDGE // 4 - 2])
    assert is_red(frame[MIDDLE, EDGE // 4 + 2])
    assert is_red(frame[MIDDLE, 3 * EDGE // 4 - 2])
    assert is_grey(frame[MIDDLE, 3 * EDGE // 4 + 2])


def test_a_sweep_draws_part_of_the_shape_clockwise_from_the_top(first_frame):
    frame = first_frame(width=1, height=1, sweep=0.25)
    assert is_red(frame[MIDDLE // 2, MIDDLE + MIDDLE // 2])
    assert is_grey(frame[MIDDLE + MIDDLE // 2, MIDDLE + MIDDLE // 2])
    assert is_grey(frame[MIDDLE // 2, MIDDLE // 2])


def test_edges_are_smooth(first_frame):
    frame = first_frame(shape="ellipse", width=0.7, height=0.7)
    reds = frame[:, :, 0]
    assert ((reds > GREY + 10) & (reds < 245)).any()


def test_softness_widens_the_edge(first_frame):
    def blended(**settings) -> int:
        reds = first_frame(shape="ellipse", width=0.7, height=0.7, **settings)
        return int(((reds[:, :, 0] > GREY + 5) & (reds[:, :, 0] < 250)).sum())

    assert blended(softness=0.1) > 3 * blended()


def test_opacity_mixes_the_colour_with_the_video(first_frame):
    frame = first_frame(width=1, height=1, opacity=0.5)
    assert frame[MIDDLE, MIDDLE] == pytest.approx(
        [(255 + GREY) / 2, GREY / 2, GREY / 2], abs=2
    )


def test_no_size_draws_nothing(first_frame):
    assert all(is_grey(p) for p in first_frame(width=0, height=0.5).reshape(-1, 3))


@pytest.mark.parametrize(
    ("clockwise", "lit", "dark"),
    [
        (True, (1, 1), ((0, 1), (1, 0))),
        (False, (0, 1), ((1, 1), (0, 0))),
    ],
)
def test_a_sweep_starts_at_its_sweep_from_and_runs_the_way_it_is_told(
    first_frame, clockwise, lit, dark
):
    frame = first_frame(
        width=1, height=1, sweep=0.25, sweep_from=90, clockwise=clockwise
    )

    def at(cell):
        return frame[MIDDLE // 2 + cell[0] * MIDDLE, MIDDLE // 2 + cell[1] * MIDDLE]

    assert is_red(at(lit))
    assert all(is_grey(at(cell)) for cell in dark)


def moving_box(tmp_path, **settings) -> np.ndarray:
    across = [{"at": 0, "value": 0}, {"at": 29 / 30, "value": 1}]
    return look_frames("shape", EDGE, frames=30, cache=tmp_path, x=across, **settings)


def test_motion_fps_holds_each_picture_and_ends_on_the_last(tmp_path):
    every = moving_box(tmp_path)
    held = moving_box(tmp_path, motion_fps=12)
    assert (held[:3] == every[0]).all()
    assert (held[3:5] == every[3]).all()
    assert (held[5:8] == every[5]).all()
    assert (held[29] == every[29]).all()


@pytest.mark.parametrize("motion_fps", [0, 30, 60])
def test_motion_fps_at_zero_or_the_video_rate_draws_the_same_layer(
    tmp_path, motion_fps
):
    every = moving_box(tmp_path)
    layers = set(tmp_path.iterdir())
    assert (moving_box(tmp_path, motion_fps=motion_fps) == every).all()
    assert set(tmp_path.iterdir()) == layers


def quick_box(tmp_path, frames=30, **settings) -> np.ndarray:
    across = [{"at": 0, "value": -0.25}, {"at": 9 / 30, "value": 1.25}]
    return look_frames(
        "shape",
        4 * EDGE,
        frames=frames,
        cache=tmp_path,
        colour="#ff0000",
        x=across,
        width=0.25,
        height=0.25,
        **settings,
    )


def test_a_fast_box_has_a_smooth_ramp_with_no_steps_along_its_path(tmp_path):
    sharp = quick_box(tmp_path)[5, 2 * EDGE, :, 0]
    blurred = quick_box(tmp_path, motion_blur=1)[5, 2 * EDGE, :, 0]
    assert np.abs(np.diff(sharp)).max() > 60
    steps = np.diff(blurred)
    assert np.abs(steps).max() < 8
    peak = int(blurred.argmax())
    assert (steps[:peak] >= -2).all() and (steps[peak:] <= 2).all()
    assert (blurred > GREY + 5).sum() > 1.5 * (sharp > GREY + 5).sum()


def test_motion_blur_leaves_the_frames_at_rest_as_they_were(tmp_path):
    sharp = quick_box(tmp_path, frames=15)
    blurred = quick_box(tmp_path, frames=15, motion_blur=1)
    assert (blurred[10:] == sharp[10:]).all()


def test_a_box_that_grows_fast_is_blurred_at_its_edges(tmp_path):
    growing = [{"at": 0, "value": 0.1}, {"at": 9 / 30, "value": 1}]
    found = look_frames(
        "shape", EDGE, frames=10, cache=tmp_path, width=growing, motion_blur=1
    )
    assert np.abs(np.diff(found[5, MIDDLE, :, 0])).max() < 60


def test_motion_blur_with_motion_fps_is_refused(tmp_path):
    with pytest.raises(UserError, match="held pictures have no movement to blur"):
        moving_box(tmp_path, motion_blur=0.5, motion_fps=12)


@pytest.mark.parametrize(
    "moving",
    [
        {"x": [{"at": 0, "value": -0.5}, {"at": 9 / 30, "value": 1.5}], "width": 1},
        {
            "x": 0.1,
            "anchor": "left",
            "width": [{"at": 0, "value": 0}, {"at": 9 / 30, "value": 2}],
        },
    ],
    ids=["moving along its length", "growing along its length"],
)
def test_a_thin_fast_bar_keeps_its_thickness_and_strength(tmp_path, moving):
    wide, high = 640, 360
    sharp, blurred = (
        look_frames(
            "shape",
            wide,
            frame_height=high,
            frames=10,
            cache=tmp_path,
            colour="#ff0000",
            height=0.011,
            motion_blur=motion_blur,
            **moving,
        )[5, :, :, 0]
        for motion_blur in (0, 1)
    )
    column = 300
    sharp_across, blurred_across = (
        (picture[:, column] - GREY) / (255 - GREY) for picture in (sharp, blurred)
    )
    steps_along = np.diff(blurred[high // 2, 100:])
    assert blurred_across.max() == pytest.approx(1, abs=0.02)
    assert (blurred_across > 0.5).sum() == (sharp_across > 0.5).sum()
    assert blurred_across.sum() == pytest.approx(sharp_across.sum(), rel=0.05)
    assert np.abs(steps_along).max() < 8
