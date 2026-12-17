import sys

import cv2
import numpy as np
import pytest

from pocketmagpie import framing
from pocketmagpie.framing import (
    Crop,
    Subject,
    TrackPoint,
    find_subjects,
    follow_path,
    main_subject,
    subject_kind,
    subject_track,
    view,
)
from pocketmagpie.scan import Video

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


def test_a_whole_picture_fits_unless_you_crop_it():
    assert view(TALL, 1, None, None, "fit") == (0, 0, 1, 1)
    assert view(TALL, 9 / 32, None, Crop(), "fit") == (0.25, 0, 0.5, 1)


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
    return [left for _, left, _ in path]


def test_the_crop_moves_with_a_subject_that_walks_across():
    track = walking(0.2, 0.3, 0.4, 0.5, 0.6, 0.7)
    path = follow_path(WIDE, VERTICAL, track, None, "fill", 0, 2)
    assert [at for at, _, _ in path] == [0.5, 1.5, 2.5, 3.5, 4.5, 5.5]
    assert lefts(path) == sorted(lefts(path))
    assert lefts(path)[0] < lefts(path)[-1]
    assert lefts(path)[0] == pytest.approx(0.2 - VERTICAL * 1080 / 1920 / 2)
    assert {top for _, _, top in path} == {0}


def test_smoothing_flattens_a_jump_of_one_second():
    track = walking(0.3, 0.3, 0.7, 0.3, 0.3, 0.3)
    sharp = lefts(follow_path(WIDE, VERTICAL, track, None, "fill", 0, 2))
    smooth = lefts(follow_path(WIDE, VERTICAL, track, None, "fill", 1, 2))
    assert max(smooth) < max(sharp)
    assert max(smooth) == pytest.approx(sum(sharp[1:4]) / 3, abs=0.02)


def test_the_top_speed_caps_a_jump():
    track = walking(0.2, 0.2, 0.8, 0.8)
    path = follow_path(WIDE, VERTICAL, track, None, "fill", 0, 0.1)
    steps = [b - a for a, b in zip(lefts(path), lefts(path)[1:], strict=False)]
    assert steps == pytest.approx([0, 0.1, 0.1], abs=1e-9)


def test_a_hand_set_axis_keeps_still_and_a_whole_picture_has_no_path():
    track = walking(0.2, 0.4, 0.6, 0.8)
    held = follow_path(WIDE, VERTICAL, track, Crop(x=0.5), "fill", 0, 2)
    assert len(set(lefts(held))) == 1
    assert follow_path(WIDE, VERTICAL, track, None, "fit", 0, 2) == []
    assert follow_path(WIDE, VERTICAL, track[:1], None, "fill", 0, 2) == []
    assert follow_path(WIDE, VERTICAL, [], None, "fill", 0, 2) == []


def test_the_box_stays_inside_the_picture():
    track = walking(0.0, 0.0, 1.0, 1.0)
    path = follow_path(WIDE, VERTICAL, track, None, "fill", 1, 2)
    width = VERTICAL * 1080 / 1920
    assert all(0 <= left <= 1 - width + 1e-9 for left in lefts(path))


def test_two_points_make_a_path_and_the_speed_counts_the_seconds_between_them():
    track = [
        TrackPoint(at=0.5, box=(0.1, 0.4, 0.1, 0.2)),
        TrackPoint(at=2.5, box=(0.8, 0.4, 0.1, 0.2)),
    ]
    path = follow_path(WIDE, VERTICAL, track, None, "fill", 0, 0.1)
    assert lefts(path)[1] - lefts(path)[0] == pytest.approx(0.2)


def test_a_subject_that_moves_up_and_down_moves_the_top_of_the_box():
    track = [
        TrackPoint(at=n + 0.5, box=(0.4, 0.1 + 0.2 * n, 0.2, 0.1)) for n in range(3)
    ]
    path = follow_path(TALL, 1080 / 960, track, None, "fill", 0, 2)
    tops = [top for _, _, top in path]
    assert tops == sorted(tops)
    assert tops[0] < tops[-1]
    assert {left for _, left, _ in path} == {0}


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
