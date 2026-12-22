import json
import sys

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.scan import scan
from pocketmagpie.sheets import crop_around, frames_to_show
from pocketmagpie.state import open_folder

cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def blob(left, width=8):
    matte = np.zeros((20, 40), bool)
    matte[4:16, left : left + width] = True
    return matte


def test_the_first_the_last_and_both_sides_of_the_two_biggest_changes_are_shown():
    mattes = [blob(2)] * 13 + [blob(20)] * 17 + [blob(21)] * 10 + [blob(30)] * 3
    shown = frames_to_show(iter(mattes))
    assert {0, 12, 13, 39, 40, 42} <= set(shown)
    assert len(shown) == 8
    assert shown == sorted(set(shown))


def test_a_frame_found_next_to_an_empty_one_is_a_big_change():
    mattes = [blob(2)] * 30
    mattes[17] = np.zeros_like(blob(2))
    mattes[24] = blob(3)
    assert {16, 17, 18} <= set(frames_to_show(mattes))


def test_the_other_frames_are_spread_evenly():
    assert frames_to_show([blob(2)] * 71) == [0, 10, 20, 30, 40, 50, 60, 70]
    assert frames_to_show([blob(2)] * 3) == [0, 1, 2]


def test_the_crop_has_half_the_box_added_on_each_side_within_the_frame():
    assert crop_around((0.4, 0.4, 0.2, 0.1), 100, 100) == (30, 35, 70, 55)
    assert crop_around((0, 0.5, 0.4, 0.4), 100, 100) == (0, 30, 60, 100)


@pytest.mark.parametrize(
    ("box", "size"),
    [((0, 0.5, 1, 0.01), (100, 50)), ((0.5, 0, 0.01, 1), (50, 100))],
)
def test_a_thin_box_is_cropped_no_longer_than_twice_as_one_side_as_the_other(box, size):
    left, top, right, bottom = crop_around(box, 100, 100)
    assert (right - left, bottom - top) == size


def disc_clip(folder):
    ball = "if(lt(hypot(X-320\\,Y-180)\\,70)\\,255\\,60)"
    source = f"color=s=640x360:r=10:d=2,format=gray,geq=lum='{ball}'"
    ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "yuv420p", folder / "d.mp4")
    scan(open_folder(folder))
    pmag("proxies")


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
