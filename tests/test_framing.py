import sys

import cv2
import numpy as np
import pytest

from pocketmagpie import framing
from pocketmagpie.framing import Crop, Subject, find_subjects, main_subject, view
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
    # They only pass by.
    assert main_subject([pair, [thing], [thing]]) == (0, 0, 0.5, 0.5)
    assert main_subject([[], [], [thing]]) is None
    assert main_subject([]) is None


@pytest.mark.parametrize(
    ("subject", "crop", "expected"),
    [
        (None, None, (0, 0.25, 1, 0.5)),
        ((0.2, 0.3, 0.2, 0.2), None, (0, 0.15, 1, 0.5)),  # In the middle.
        ((0.2, 0.2, 0.2, 0.7), None, (0, 0.15, 1, 0.5)),  # Too tall: from the head.
        ((0.2, 0.9, 0.2, 0.1), None, (0, 0.5, 1, 0.5)),  # At the edge.
        ((0.2, 0.3, 0.2, 0.2), Crop(y=0.7), (0, 0.45, 1, 0.5)),
        # Closer, around the subject, with your x.
        ((0.2, 0.4, 0.2, 0.1), Crop(x=0.6, zoom=2), (0.35, 0.325, 0.5, 0.25)),
        ((0.2, 0.1, 0.2, 0.8), Crop(y=0.6), (0, 0.35, 1, 0.5)),
        (None, Crop(x=0.95, y=0, zoom=2), (0.5, 0, 0.5, 0.25)),
    ],
)
def test_a_crop_is_around_the_subject_or_where_you_want_it(subject, crop, expected):
    shape = 1080 / 960  # Half as high as the clip.
    assert view(TALL, shape, subject, crop, "fill") == pytest.approx(expected)


def test_a_whole_picture_fits_unless_you_crop_it():
    assert view(TALL, 1, None, None, "fit") == (0, 0, 1, 1)
    assert view(TALL, 9 / 32, None, Crop(), "fit") == (0.25, 0, 0.5, 1)


@pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision")
def test_apple_vision_finds_what_stands_out(monkeypatch):
    picture = np.full((360, 640, 3), 60, np.uint8)
    cv2.circle(picture, (160, 100), 70, (255, 40, 20), -1)
    monkeypatch.setattr(framing, "SUREST", 0.1)  # A disc isn't much of an object.
    [found] = find_subjects(picture)
    assert found.kind == "object"
    assert found.box == pytest.approx((0.14, 0.08, 0.22, 0.39), abs=0.06)
    monkeypatch.setattr(framing, "SUREST", 1.1)
    assert find_subjects(picture) == []
