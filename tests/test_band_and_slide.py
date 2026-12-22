import math
import subprocess
from pathlib import Path

import numpy as np
import pytest
from contracts.checks import (
    EDGE,
    FPS,
    WINDOW_FRAMES,
    decode,
    shot_frames,
    transitioned,
    window_of,
)

from pocketmagpie import mattes
from pocketmagpie.layers.radial import STRAIGHT_MOVE_SAMPLES
from pocketmagpie.tools import find_tool
from pocketmagpie.transitions.base import Window, off_the_frame
from pocketmagpie.transitions.slide import _shifts, _travelled, slide

MIDDLE = WINDOW_FRAMES // 2
DIFFERENT = 20
FRAMES = 11
HALFWAY = 5
UNSEEN_STEP = 10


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


def test_a_sharp_slide_has_one_sample_and_a_blurred_one_has_many_spread_evenly():
    assert _shifts(0) == [0]
    shifts = _shifts(0.6)
    assert len(shifts) == STRAIGHT_MOVE_SAMPLES == 64
    assert shifts[0] == pytest.approx(-0.3) and shifts[-1] == pytest.approx(0.3)
    assert np.diff(shifts) == pytest.approx([0.6 / 63] * 63)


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


def test_a_sharp_slide_is_one_overlay_by_the_size_of_the_frame_along_its_angle():
    sharp = slide(WINDOW, angle=45, way="out")
    assert sharp.startswith("[b][a]overlay=x='100.000000*")
    assert ":y='60.000000*" in sharp and sharp.count("overlay=") == 1
    assert "mix=" not in sharp


def test_a_blurred_slide_averages_crops_of_the_moving_shot_and_overlays_once():
    graph = slide(WINDOW, angle=45, blur=0.6)
    assert graph.count("crop=") == 64 and "mix=inputs=64" in graph
    assert graph.count("overlay=") == 1


def slid(width, height, still="red", moving="blue", way="in", **settings):
    on = Window(width, height, FPS, FRAMES, Path())
    solid = f"s={width}x{height}:r={FPS}:d={FRAMES / FPS:.6f}"
    shots = (still, moving) if way == "in" else (moving, still)
    command = [find_tool("ffmpeg"), "-v", "error"]
    for shot in shots:
        command += ["-f", "lavfi", "-i", f"color={shot}:{solid}"]
    graph = f"[0:v]format=gbrp[a];[1:v]format=gbrp[b];{slide(on, way=way, **settings)}"
    command += ["-filter_complex", graph, "-frames:v", str(FRAMES)]
    command += ["-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(int)


def biggest_jump(frame):
    return max(np.abs(np.diff(frame, axis=axis)).max() for axis in (0, 1))


@pytest.mark.parametrize("way", ["in", "out"])
@pytest.mark.parametrize("angle", [0, 45, 90, 225])
def test_a_blurred_slide_shows_no_repeated_edges(way, angle):
    side = 640 if angle % 90 == 0 else 320
    frames = slid(side, side, way=way, angle=angle, blur=1, ease="linear")
    assert biggest_jump(frames[HALFWAY]) <= UNSEEN_STEP


def shares(low, high, along):
    return np.clip((along - low) / (high - low), 0, 1)


@pytest.mark.parametrize("angle", [0, 30])
def test_the_smear_is_as_wide_as_blur_says_and_travels_along_the_angle(angle):
    side = 320
    frame = slid(side, side, angle=angle, blur=0.2, ease="linear")[HALFWAY]
    centres = (np.arange(side) + 0.5) / side
    inside = 1 - centres[None, :].repeat(side, axis=0)
    down = off_the_frame(angle)[1]
    if down:
        inside = np.minimum(inside, (1 - centres[:, None]) / down)
    covered = 255 * shares(0.4, 0.6, inside)
    assert np.abs(frame[..., 2] - covered).max() <= UNSEEN_STEP
    assert np.abs(frame[..., 0] - (255 - covered)).max() <= UNSEEN_STEP
    untouched = inside < 0.39
    assert (frame[untouched] == [frame[-1, -1]]).all()


@pytest.mark.parametrize(("shade", "apart"), [("white", 0), ("0x808080", 1)])
@pytest.mark.parametrize("angle", [0, 45])
def test_a_smear_over_a_shot_of_the_same_shade_has_no_fringe(shade, apart, angle):
    frames = slid(64, 36, still=shade, moving=shade, angle=angle, blur=1)
    assert np.abs(frames - frames[0, 0, 0]).max() <= apart


@pytest.mark.parametrize("way", ["in", "out"])
def test_a_blurred_slide_starts_and_ends_on_one_whole_shot(way):
    frames = slid(64, 36, way=way, angle=30, blur=1)
    red, blue = frames[..., 0], frames[..., 2]
    first, last = (red, blue) if way == "in" else (blue, red)
    assert first[0].min() > 250 and last[-1].min() > 250
