import sys

import cv2
import numpy as np
import pytest

from pocketmagpie import framing
from pocketmagpie.follow import follow_path
from pocketmagpie.framing import (
    Crop,
    Subject,
    TrackPoint,
    find_subjects,
    main_subject,
    subject_kind,
    subject_track,
    view,
)
from pocketmagpie.keys import Key
from pocketmagpie.scan import Video
from pocketmagpie.timing import reel_time

FACTS = dict.fromkeys(("primaries", "transfer", "matrix"))
TALL = Video(
    width=1080, height=1920, rotation=0, fps=30, nominal_fps=30, start=0,
    duration=5, bit_depth=8, **FACTS,
)  # fmt: skip


def person(*box):
    return Subject(kind="person", box=box)


def test_the_subject_is_the_people_or_else_the_object():
    thing = Subject(kind="object", box=(0, 0, 0.5, 0.5))
    pair = [person(0.1, 0.3, 0.2, 0.4), person(0.5, 0.2, 0.2, 0.4), thing]
    assert main_subject([pair, [thing]]) == pytest.approx((0.1, 0.2, 0.6, 0.5))
    jump = [person(0.8, 0.8, 0.2, 0.2)]
    assert main_subject([pair, pair, jump]) == pytest.approx((0.1, 0.2, 0.6, 0.5))
    assert main_subject([pair, [thing], [thing]]) == (0, 0, 0.5, 0.5)
    assert main_subject([[], [], [thing]]) is None
    assert main_subject([]) is None


@pytest.mark.parametrize(
    ("subject", "crop", "expected"),
    [
        (None, None, (0, 0.25, 1, 0.5)),
        (None, Crop(mode="fit"), (0, 0, 1, 1)),
        ((0.2, 0.3, 0.2, 0.2), None, (0, 0.15, 1, 0.5)),
        ((0.2, 0.2, 0.2, 0.7), None, (0, 0.15, 1, 0.5)),
        ((0.2, 0.9, 0.2, 0.1), None, (0, 0.5, 1, 0.5)),
        ((0.2, 0.3, 0.2, 0.2), Crop(y=0.7), (0, 0.45, 1, 0.5)),
        ((0.2, 0.4, 0.2, 0.1), Crop(x=0.6, zoom=2), (0.35, 0.325, 0.5, 0.25)),
        ((0.2, 0.1, 0.2, 0.8), Crop(y=0.6), (0, 0.35, 1, 0.5)),
        (None, Crop(x=0.95, y=0, zoom=2), (0.5, 0, 0.5, 0.25)),
    ],
)
def test_a_crop_is_around_the_subject_or_where_you_want_it(subject, crop, expected):
    shape = 1080 / 960
    assert view(TALL, shape, subject, crop, "fill") == pytest.approx(expected)


@pytest.mark.parametrize(
    ("crop", "expected"),
    [
        (Crop(mode="fill"), (0, 0.25, 1, 0.5)),
        (Crop(behind="blur"), (0, 0, 1, 1)),
        (Crop(mode="fit", behind="blur"), (0, 0, 1, 1)),
    ],
)
def test_a_format_that_fits_shows_the_whole_picture_unless_the_crop_fills(
    crop, expected
):
    assert view(TALL, 1080 / 960, None, crop, "fit") == pytest.approx(expected)


def test_a_whole_picture_fits_unless_you_crop_it():
    assert view(TALL, 1, None, None, "fit") == (0, 0, 1, 1)
    assert view(TALL, 9 / 32, None, Crop(), "fit") == (0.25, 0, 0.5, 1)


def test_a_fitted_clip_cannot_be_placed():
    with pytest.raises(ValueError, match="Fix: leave out x, y and zoom"):
        Crop(mode="fit", zoom=2)


@pytest.mark.parametrize("wrong", ["#12345", "red", "Blur", "#12345g"])
def test_only_a_colour_or_black_or_blur_can_be_behind(wrong):
    with pytest.raises(ValueError, match="Fix: use black, blur or a colour"):
        Crop(behind=wrong)


def test_a_colour_behind_a_clip_is_kept_as_written():
    assert Crop(behind="#1a1A1a").behind == "#1a1A1a"


def test_a_crop_leaves_out_a_mode_and_a_behind_that_are_not_chosen():
    assert Crop(x=0.5).model_dump() == {"x": 0.5, "y": None, "zoom": 1}


def test_a_crop_keeps_a_mode_and_a_behind_that_are_chosen():
    assert Crop(mode="fit", behind="blur").model_dump()["behind"] == "blur"


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision")
def test_apple_vision_finds_what_stands_out(monkeypatch):
    picture = np.full((360, 640, 3), 60, np.uint8)
    cv2.circle(picture, (160, 100), 70, (255, 40, 20), -1)
    monkeypatch.setattr(framing, "SUREST", 0.1)
    [found] = find_subjects(picture)
    assert found.kind == "object"
    assert found.box == pytest.approx((0.14, 0.08, 0.22, 0.39), abs=0.06)
    monkeypatch.setattr(framing, "SUREST", 1.1)
    assert find_subjects(picture) == []


WIDE = Video(
    width=1920, height=1080, rotation=0, fps=30, nominal_fps=30, start=0,
    duration=6, bit_depth=8, **FACTS,
)  # fmt: skip
VERTICAL = 9 / 16


def walking(*centres):
    return [
        TrackPoint(at=n + 0.5, box=(x - 0.05, 0.4, 0.1, 0.2))
        for n, x in enumerate(centres)
    ]


def lefts(path):
    return [point.left for point in path]


def follow(
    track,
    *,
    crop=None,
    mode="fill",
    smoothing=0,
    limit=2,
    speed=1,
    start=0,
    footage=None,
):
    return follow_path(
        WIDE, VERTICAL, track, crop, mode,
        smoothing=smoothing, limit=limit, speed=speed, start=start, footage=footage,
    )  # fmt: skip


CROP_WIDTH = VERTICAL * 1080 / 1920


def test_the_crop_moves_with_a_subject_that_walks_across():
    path = follow(walking(0.2, 0.3, 0.4, 0.5, 0.6, 0.7))
    assert [point.at for point in path] == [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]
    assert lefts(path) == sorted(lefts(path))
    assert lefts(path)[0] == pytest.approx(0.2 - CROP_WIDTH / 2)
    assert {point.top for point in path} == {0}


def test_times_count_from_the_start_of_the_clip_in_the_reel():
    path = follow(walking(0.2, 0.3, 0.4), speed=2, start=0.5)
    assert [point.at for point in path] == [0, 0.5, 1]


def test_smoothing_is_the_seconds_averaged_around_each_moment():
    track = walking(0.3, 0.3, 0.7, 0.3, 0.3, 0.3)
    sharp = lefts(follow(track))
    peak = sharp[2]
    for window, expected in [(0.5, 0.875), (1, 0.75), (2, 0.5)]:
        smooth = lefts(follow(track, smoothing=window))
        flat = sharp[0]
        assert smooth[2] == pytest.approx(flat + (peak - flat) * expected)
    assert lefts(follow(track, smoothing=0.5)) != lefts(follow(track, smoothing=0))
    assert lefts(follow(track, smoothing=1.5)) != lefts(follow(track, smoothing=2))


def test_smoothing_keeps_the_subject_in_view_at_the_start_and_the_end():
    track = [
        TrackPoint(at=n + 0.5, box=(0.02 + 0.12 * n, 0.4, 0.1, 0.2)) for n in range(8)
    ]
    for point, found in zip(track, follow(track, smoothing=2), strict=True):
        centre = point.box[0] + 0.05
        assert found.left + 0.04 < centre < found.left + CROP_WIDTH - 0.04


def test_the_top_speed_caps_a_jump():
    path = follow(walking(0.2, 0.2, 0.8, 0.8), limit=0.1)
    steps = [b - a for a, b in zip(lefts(path), lefts(path)[1:], strict=False)]
    assert steps == pytest.approx([0, 0.1, 0.1], abs=1e-9)


def test_the_top_speed_is_per_second_of_the_reel_whatever_the_speed_of_the_shot():
    path = follow(walking(0.2, 0.2, 0.8, 0.8), limit=0.1, speed=2)
    steps = [b - a for a, b in zip(lefts(path), lefts(path)[1:], strict=False)]
    assert steps == pytest.approx([0, 0.05, 0.05], abs=1e-9)


def test_a_hand_set_axis_keeps_still_and_a_whole_picture_has_no_path():
    track = walking(0.2, 0.4, 0.6, 0.8)
    assert len(set(lefts(follow(track, crop=Crop(x=0.5))))) == 1
    assert follow(track, mode="fit") == ()
    assert follow(track, mode="fill", crop=Crop(mode="fit", behind="blur")) == ()
    assert follow(track, mode="fit", crop=Crop(behind="blur")) == ()
    assert follow(track[:1]) == ()
    assert follow([]) == ()


def test_the_box_stays_inside_the_picture():
    path = follow(walking(0.0, 0.0, 1.0, 1.0), smoothing=1)
    assert all(0 <= left <= 1 - CROP_WIDTH + 1e-9 for left in lefts(path))


def test_two_points_make_a_path_and_the_speed_counts_the_seconds_between_them():
    track = [
        TrackPoint(at=0.5, box=(0.1, 0.4, 0.1, 0.2)),
        TrackPoint(at=2.5, box=(0.8, 0.4, 0.1, 0.2)),
    ]
    path = follow(track, limit=0.1)
    assert lefts(path)[1] - lefts(path)[0] == pytest.approx(0.2)


def test_a_subject_that_moves_up_and_down_moves_the_top_of_the_box():
    track = [
        TrackPoint(at=n + 0.5, box=(0.4, 0.1 + 0.2 * n, 0.2, 0.1)) for n in range(3)
    ]
    path = follow_path(
        TALL, 1080 / 960, track, None, "fill", smoothing=0, limit=2, speed=1, start=0
    )
    tops = [point.top for point in path]
    assert tops == sorted(tops)
    assert tops[0] < tops[-1]
    assert set(lefts(path)) == {0}


def test_the_track_has_a_box_for_each_second_of_the_main_kind():
    thing = Subject(kind="object", box=(0, 0, 0.5, 0.5))
    seconds = [
        [person(0.1, 0.1, 0.1, 0.1), thing],
        [person(0.2, 0.1, 0.1, 0.1), person(0.5, 0.3, 0.1, 0.1)],
        [thing],
        [person(0.6, 0.1, 0.1, 0.1)],
    ]
    assert subject_kind(seconds) == "person"
    assert subject_kind([[], [thing], [thing]]) == "object"
    assert subject_kind([[], [], [thing]]) is None
    assert subject_kind([[thing], []]) == "object"
    track = subject_track(seconds, 2, "person")
    assert [point.at for point in track] == [2.5, 3.5, 5.5]
    wanted = [(0.1, 0.1, 0.1, 0.1), (0.2, 0.1, 0.4, 0.3), (0.6, 0.1, 0.1, 0.1)]
    for point, box in zip(track, wanted, strict=True):
        assert point.box == pytest.approx(box)


def test_a_reversed_path_counts_back_through_a_keyed_speed():
    ramp = [Key(at=0, value=1), Key(at=3, value=3)]
    track = walking(0.2, 0.3, 0.4)
    path = follow(track, speed=ramp, start=0.5, footage=2)
    wanted = [-reel_time(ramp, 2 - (n + 0.5 - 0.5)) for n in range(3)]
    assert [point.at for point in path] == pytest.approx(wanted)
    assert lefts(path) == lefts(follow(track, speed=ramp, start=0.5))
