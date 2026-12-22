import json
import sys

import cv2
import numpy as np
import pytest
from helpers import disc_clip, pmag
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.sheets import crop_around, crop_size, frames_to_show, nearest_box
from pocketmagpie.state import open_folder

cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def blob(left, width=8):
    matte = np.zeros((20, 40), bool)
    matte[4:16, left : left + width] = True
    return matte


def sized(share):
    return blob(2, round(8 * share))


def test_the_first_the_last_and_both_sides_of_the_two_biggest_area_changes_are_shown():
    mattes = [sized(1)] * 13 + [sized(2)] * 17 + [sized(0.5)] * 10 + [sized(0.75)] * 3
    shown = frames_to_show(iter(mattes))
    assert {0, 12, 13, 29, 30, 42} <= set(shown)
    assert len(shown) == 8
    assert shown == sorted(set(shown))


def test_both_sides_of_an_edge_of_the_longest_empty_run_are_shown():
    mattes = [blob(2)] * 30
    mattes[5] = np.zeros_like(blob(2))
    mattes[17:20] = [np.zeros_like(blob(2))] * 3
    assert {16, 17} <= set(frames_to_show(mattes))
    mattes[:6] = [np.zeros_like(blob(2))] * 6
    assert {5, 6} <= set(frames_to_show(mattes))


def test_short_empty_runs_do_not_crowd_out_a_half_cut_off_subject():
    mattes = [sized(1)] * 90
    for number in (8, 9, 20, 21):
        mattes[number] = np.zeros_like(blob(2))
    mattes[41:48] = [sized(0.5)] * 7
    assert set(frames_to_show(mattes)) & set(range(41, 48))


def test_motion_does_not_crowd_out_a_half_cut_off_subject():
    mattes = [blob(number * 7 % 30) for number in range(90)]
    mattes[10:16] = [blob(number * 7 % 30, 4) for number in range(10, 16)]
    assert set(frames_to_show(mattes)) & set(range(10, 16))


def test_the_other_frames_are_spread_evenly():
    assert frames_to_show([blob(2)] * 71) == [0, 10, 20, 30, 40, 50, 60, 70]
    assert frames_to_show([blob(2)] * 3) == [0, 1, 2]


def test_every_crop_is_as_large_as_the_largest_box_with_half_added_on_each_side():
    boxes = [(0.1, 0.4, 0.2, 0.05), (0.7, 0.4, 0.1, 0.1)]
    assert crop_size(boxes, 100, 100) == (40, 20)


def test_each_crop_is_centred_on_its_own_frame_and_stays_inside_the_picture():
    assert crop_around((0.4, 0.4, 0.2, 0.1), (40, 20), 100, 100) == (30, 35, 70, 55)
    assert crop_around((0.9, 0, 0.1, 0.1), (40, 20), 100, 100) == (60, 0, 100, 20)


@pytest.mark.parametrize(
    ("box", "size"),
    [((0, 0.5, 1, 0.01), (100, 50)), ((0.5, 0, 0.01, 1), (50, 100))],
)
def test_a_thin_box_is_cropped_no_longer_than_twice_as_one_side_as_the_other(box, size):
    assert crop_size([box], 100, 100) == size


def test_a_frame_with_nothing_found_is_cropped_like_the_nearest_that_has_something():
    boxes = {2: (0, 0, 0.1, 0.1), 9: (0.5, 0.5, 0.1, 0.1)}
    assert [nearest_box(boxes, n) for n in (0, 4, 8)] == [boxes[2], boxes[2], boxes[9]]


@pytest.fixture
def cut(tmp_path, monkeypatch):
    folder = tmp_path / "Trip"
    folder.mkdir()
    open_folder(folder)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(
        "pocketmagpie.cutouts.mattes_in",
        lambda pictures, *_: ([each[..., 0] > 200] for each in pictures),
    )
    disc_clip(folder)
    return folder


def near(picture, colour):
    return (np.abs(picture.astype(int) - colour).max(axis=2) < 80).sum()


def test_the_sheet_shows_the_outline_and_the_cut_out_on_magenta(cut):
    made = pmag("cutouts", "c001")
    assert made["sheet"].endswith(f"cutouts-{made['id']}.jpg")
    sheet = cv2.imread(made["sheet"])
    assert sheet.shape[1] == 1200
    assert near(sheet, (255, 0, 255)) > 10_000
    assert near(sheet, (0, 255, 255)) > 500


def test_a_cut_out_says_whether_it_was_checked_and_what_to_do_next(cut):
    made = pmag("cutouts", "c001")
    assert made["check"] is None
    said = CliRunner().invoke(app, ["cutouts", "c001"]).stdout
    assert made["sheet"] in said
    assert f"pmag check-cutout {made['id']} good|bad" in said
    pmag("check-cutout", made["id"], "good", "--subject", "disc", "--seen", "whole")
    again = pmag("cutouts", "c001")
    assert (again["check"]["good"], again["check"]["seen"]) == (True, "whole")
    assert "Judged good: whole" in CliRunner().invoke(app, ["cutouts", "c001"]).stdout
    with np.load(cut / made["path"]) as saved:
        assert "sheet" not in json.loads(str(saved["report"]))
