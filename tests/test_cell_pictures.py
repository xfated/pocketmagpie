import json
import shutil

import numpy as np
import pytest
from helpers import ffmpeg, prepare_two_shots, save_fake_cutouts
from same_windows import assert_as_close, assert_same_windows, drawn

from pocketmagpie import collage
from pocketmagpie.cutouts import Of, rounded
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library, scan
from pocketmagpie.state import FolderSettings, open_folder

FPS = 30
LONG_EDGE = 640
CLIPS = {"a_test": "testsrc2", "b_mandel": "mandelbrot"}
PHOTOS = {"c_photo": "testsrc", "d_photo": "mandelbrot"}
TEST, MANDEL, BARS, ZOOM = "c001", "c002", "c003", "c004"
CLIP_SHAPE = (360, 640)
THING = {"at": (0.5, 0.5)}


def middle_oval(number):
    high, wide = CLIP_SHAPE
    down, across = np.mgrid[:high, :wide]
    x, y = (across - wide / 2) / (wide / 4), (down - high / 2) / (high / 3)
    return x**2 + y**2 < 1


def cut_out_a_thing(folder, clip, start, end):
    save_fake_cutouts(
        folder, clip, start, end, Of.things, THING["at"], CLIP_SHAPE, middle_oval
    )


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        for name, source in CLIPS.items():
            ffmpeg(
                *("-f", "lavfi", "-i", f"{source}=s=640x360:r={FPS}", "-t", "3"),
                *("-pix_fmt", "yuv420p", made / f"{name}.mp4"),
            )
        for name, source in PHOTOS.items():
            ffmpeg(
                *("-f", "lavfi", "-i", f"{source}=s=2016x1512"),
                *("-vf", "noise=alls=6", "-frames:v", "1", "-q:v", "3"),
                made / f"{name}.jpg",
            )
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": LONG_EDGE}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            prepare_two_shots(made)
        cut_out_a_thing(folder, TEST, 0, rounded(1 / FPS))
        cut_out_a_thing(folder, TEST, 0, 1.4)

    return shared_template("cell_pictures", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def window(clip, x, y, width=0.3, height=0.16, **more):
    place = {"x": x, "y": y, "width": width, "height": height}
    return {"clip": clip, "in": 0, "lands": 0, "freeze": True, "box": place, **more}


def edit(*collages, effects=()):
    return json.dumps(
        {
            "clips": [
                {"clip": TEST, "in": 0, "until": 0.5},
                {
                    "clip": MANDEL,
                    "in": 1,
                    "until": 1.2,
                    "then": {"transition": "mix", "length": 0.3},
                },
                {"clip": TEST, "in": 1.5, "until": 1.8},
            ],
            "collages": list(collages),
            "effects": list(effects),
        }
    )


def collage_of(*cells, **more):
    return {"from": 0, "to": 1.4, "columns": 2, "rows": 2, **more, "cells": list(cells)}


BORDER = {"width": 0.01, "colour": "#ffcc00"}
STILL_WINDOWS = {
    "lines_and_shapes": edit(
        collage_of(
            window(BARS, 0.2, 0.1, border=BORDER, flash={"seconds": 0.1}),
            window(ZOOM, 0.6, 0.12, round=0.6, lands=0.2, until=1.0),
            window(BARS, 0.55, 0.2, soft=0.03),
            window(ZOOM, 0.0, 0.4),
            window(BARS, 0.95, 1.0),
            window(TEST, 0.3, 0.6, freeze=False, speed=0.5),
            window(MANDEL, 0.7, 0.6, freeze=False, border=BORDER),
            window(ZOOM, 0.5, 0.82, width=0.4, turn=12, border=BORDER),
        ),
        effects=[{"effect": "grain", "from": 0, "to": 1.4}],
    ),
    "picked_without_a_background": edit(
        collage_of(
            window(BARS, 0.25, 0.2, picked=True),
            window(ZOOM, 0.75, 0.2),
            window(MANDEL, 0.25, 0.5, picked=True),
            window(TEST, 0.75, 0.5, freeze=False),
            background=None,
            highlight={"at": 0.3, "spacing": 0.2},
        )
    ),
    "windows_that_move": edit(
        collage_of(
            window(BARS, 0.25, 0.3, border=BORDER),
            window(ZOOM, 0.75, 0.3, soft=0.03),
            window(TEST, 0.5, 0.7, freeze=False),
            scale=[{"at": 0, "value": 0.92}, {"at": 1.4, "value": 1.06}],
        ),
        {**collage_of(window(BARS, 0.5, 0.5)), "background": None, "grows": 0.2},
    ),
    "a_cell_of_an_object": edit(
        collage_of(
            window(TEST, 0.3, 0.3, object=THING),
            window(BARS, 0.7, 0.7),
        )
    ),
    "a_cell_that_opens": edit(
        collage_of(
            window(BARS, 0.3, 0.3),
            window(ZOOM, 0.7, 0.3),
            window(TEST, 0.5, 0.7, freeze=False),
            to=0.5,
            opens={"cell": 1, "from": 0.2},
        )
    ),
    "windows_behind_an_object": json.dumps(
        {
            "clips": [{"clip": TEST, "in": 0, "until": 1.4}],
            "collages": [
                collage_of(
                    window(BARS, 0.35, 0.4),
                    window(ZOOM, 0.65, 0.6),
                    behind=THING,
                )
            ],
        }
    ),
}


@pytest.mark.parametrize("name", STILL_WINDOWS)
def test_windows_look_as_they_did_as_films(folder, monkeypatch, tmp_path, name):
    assert_same_windows(folder, STILL_WINDOWS[name], monkeypatch, tmp_path)


def test_windows_look_the_same_at_another_frame_rate(folder, monkeypatch, tmp_path):
    FolderSettings(
        presets={
            "draft": {"long_edge": LONG_EDGE},
            "formats": {"reels_vertical": {"fps": 24}},
        }
    ).save(folder.state / "folder.json")
    cells = [window(BARS, 0.3, 0.3, lands=0.375), window(ZOOM, 0.7, 0.7, until=1.0)]
    assert_same_windows(folder, edit(collage_of(*cells)), monkeypatch, tmp_path)


FAULTS = {
    "one_frame_late": [window(BARS, 0.3, 0.3, lands=0.5333), window(ZOOM, 0.7, 0.7)],
    "one_pixel_aside": [
        window(BARS, 0.303, 0.3, lands=0.5),
        window(ZOOM, 0.7, 0.7),
    ],
    "one_window_missing": [window(ZOOM, 0.7, 0.7)],
}


@pytest.mark.parametrize("fault", FAULTS)
def test_a_planted_fault_is_caught(folder, monkeypatch, tmp_path, fault):
    whole = [window(BARS, 0.3, 0.3, lands=0.5), window(ZOOM, 0.7, 0.7)]
    whole_drawing = drawn(
        folder.root, tmp_path / "whole", edit(collage_of(*whole)), monkeypatch
    )
    faulty = edit(collage_of(*FAULTS[fault]))
    faulty_drawing = drawn(folder.root, tmp_path / "faulty", faulty, monkeypatch)
    with pytest.raises(AssertionError, match="window brightness"):
        assert_as_close(whole_drawing, faulty_drawing)


NOISY_PHOTOS = 10


@pytest.fixture(scope="module")
def noisy_trip(shared_template):
    def build(made):
        ffmpeg(
            *("-f", "lavfi", "-i", f"testsrc2=s=640x360:r={FPS}", "-t", "3"),
            *("-pix_fmt", "yuv420p", made / "a_test.mp4"),
        )
        ffmpeg(
            *("-f", "lavfi", "-i", f"mandelbrot=s=640x360:r={FPS}", "-t", "3"),
            *("-pix_fmt", "yuv420p", made / "b_mandel.mp4"),
        )
        for number in range(NOISY_PHOTOS):
            noise = f"noise=alls=80:all_seed={number},scale=4032:3024"
            ffmpeg(
                *("-f", "lavfi", "-i", "color=gray:s=1008x756"),
                *("-vf", noise, "-frames:v", "1", "-q:v", "3"),
                made / f"photo{number}.jpg",
            )
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": 1280}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            prepare_two_shots(made)

    return shared_template("noisy_cell_pictures", build)


def test_a_frame_full_of_the_largest_pictures_looks_as_it_did(
    noisy_trip, tmp_path, monkeypatch
):
    folder = open_folder(shutil.copytree(noisy_trip, tmp_path / "Trip"))
    photos = [each for each in library(folder).files if each.path.endswith(".jpg")]
    width = 2 * collage.ONE_PICTURE_UP_TO_SHARE_OF_FRAME
    across = round(1 / width)
    cells = [
        window(
            photos[row * across + column].clip,
            (column + 0.5) * width,
            0.25 + row / 2,
            width=width,
            height=0.5,
        )
        for row in range(2)
        for column in range(across)
    ]
    full = collage_of(*cells, background=None)
    assert_same_windows(folder, edit(full), monkeypatch, tmp_path)
