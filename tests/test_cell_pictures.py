import json
import shutil

import pytest
from helpers import ffmpeg, prepare_two_shots
from same_windows import assert_same_windows, closeness, drawn

from pocketmagpie import collage
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder

FPS = 30
LONG_EDGE = 640
CLIPS = {"a_test": "testsrc2", "b_mandel": "mandelbrot"}
PHOTOS = {"c_photo": "testsrc", "d_photo": "mandelbrot"}
TEST, MANDEL, BARS, ZOOM = "c001", "c002", "c003", "c004"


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
    main = drawn(folder.root, tmp_path / "main", edit(collage_of(*whole)), monkeypatch)
    faulty = edit(collage_of(*FAULTS[fault]))
    new = drawn(folder.root, tmp_path / "new", faulty, monkeypatch)
    with pytest.raises(AssertionError, match="window brightness"):
        closeness(main, new)
