import json
import re
import shutil

import numpy as np
import pytest
from helpers import ffmpeg, prepare_two_shots, save_fake_cutouts
from same_windows import assert_as_close, assert_same_windows, drawn

from pocketmagpie import collage, render
from pocketmagpie.cutouts import Of, rounded
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder

FPS = 30
LONG_EDGE = 640
CLIPS = {"a_test": "testsrc2", "b_mandel": "mandelbrot"}
PHOTOS = {"c_photo": "testsrc", "d_photo": "mandelbrot"}
TEST, MANDEL, BARS, ZOOM, NOISE = "c001", "c002", "c003", "c004", "c005"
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
        ffmpeg(
            *("-f", "lavfi", "-i", "color=gray:s=504x378"),
            *("-vf", "noise=alls=80:all_seed=0,scale=2016:1512"),
            *("-frames:v", "1", "-q:v", "3", made / "e_noise.jpg"),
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


def collage_of(*cells, start=0, to=1.4, **more):
    landed = [{**each, "lands": max(start, each["lands"])} for each in cells]
    return {"from": start, "to": to, "columns": 2, "rows": 2, **more, "cells": landed}


BORDER = {"width": 0.01, "colour": "#ffcc00"}
IN_FRONT_OF_THE_SHOT = edit(
    collage_of(
        window(BARS, 0.3, 0.3),
        window(ZOOM, 0.7, 0.3, round=0.6, lands=0.1, until=0.3),
        window(TEST, 0.5, 0.7, freeze=False, speed=0.5),
        window(TEST, 0.2, 0.6, object=THING),
        to=0.5,
        opens={"cell": 1, "from": 0.3},
    ),
    collage_of(
        window(BARS, 0.2, 0.1, border=BORDER, flash={"seconds": 0.1}),
        window(BARS, 0.55, 0.2, soft=0.03),
        window(ZOOM, 0.0, 0.4),
        window(BARS, 0.95, 1.0),
        window(ZOOM, 0.5, 0.82, width=0.4, turn=12, border=BORDER),
        start=0.5,
        to=0.8,
    ),
    collage_of(
        window(BARS, 0.25, 0.2, picked=True),
        window(ZOOM, 0.75, 0.2),
        window(MANDEL, 0.25, 0.5, picked=True),
        start=0.8,
        to=1.1,
        background=None,
        highlight={"at": 0.9, "spacing": 0.1},
    ),
    collage_of(
        window(BARS, 0.25, 0.3, border=BORDER),
        window(ZOOM, 0.75, 0.3, soft=0.03),
        window(TEST, 0.5, 0.7, freeze=False),
        start=1.1,
        scale=[{"at": 1.1, "value": 0.92}, {"at": 1.4, "value": 1.06}],
    ),
    collage_of(window(BARS, 0.5, 0.5), start=1.1, background=None, grows=0.2),
    effects=[{"effect": "grain", "from": 0, "to": 1.4}],
)
BEHIND_AN_OBJECT = json.dumps(
    {
        "clips": [{"clip": TEST, "in": 0, "until": 1.4}],
        "collages": [
            collage_of(window(BARS, 0.3, 0.2), window(ZOOM, 0.7, 0.82), behind=THING)
        ],
    }
)


# A drawing shows this fault of ffmpeg 8.0.1 only now and then, and never with AVX-512.
MOVIE_STRAIGHT_INTO_ZSCALE = re.compile(r"movie=[^,;]+,zscale")


def graphs_reading_films(monkeypatch):
    graphs = []
    move_long_ones_to_files = render.with_long_filters_in_files

    def kept(folder, options):
        graphs.extend(each for each in map(str, options) if "movie=" in each)
        return move_long_ones_to_files(folder, options)

    monkeypatch.setattr(render, "with_long_filters_in_files", kept)
    return graphs


@pytest.mark.parametrize(
    "shown", [IN_FRONT_OF_THE_SHOT, BEHIND_AN_OBJECT], ids=["in_front", "behind"]
)
def test_windows_look_as_films_do_and_no_film_feeds_zscale_directly(
    folder, monkeypatch, tmp_path, shown
):
    graphs = graphs_reading_films(monkeypatch)
    assert_same_windows(folder, shown, monkeypatch, tmp_path)
    assert graphs and not any(map(MOVIE_STRAIGHT_INTO_ZSCALE.search, graphs))


def test_a_planted_fault_in_any_window_is_caught(folder, monkeypatch, tmp_path):
    def shown(*cells):
        growing = [{"at": 0, "value": 0.6}, {"at": 1.4, "value": 1.2}]
        return edit(collage_of(*cells, scale=growing))

    whole = drawn(
        folder.root,
        tmp_path / "whole",
        shown(
            window(BARS, 0.25, 0.2, lands=0.5, until=1),
            window(ZOOM, 0.75, 0.2, lands=0.5, until=1),
            window(BARS, 0.25, 0.4, lands=0.5, until=1),
            window(ZOOM, 0.75, 0.4, lands=0.5, until=1),
            window(BARS, 0.25, 0.6),
            window(ZOOM, 0.75, 0.6),
        ),
        monkeypatch,
    )
    faulty = drawn(
        folder.root,
        tmp_path / "faulty",
        shown(
            window(BARS, 0.25, 0.2, lands=0.5333, until=1),
            window(ZOOM, 0.75, 0.2, lands=0.4667, until=1),
            window(BARS, 0.25, 0.4, lands=0.5, until=0.9667),
            window(ZOOM, 0.75, 0.4, lands=0.5, until=1.0333),
            window(BARS, 0.254, 0.6),
        ),
        monkeypatch,
    )
    worst_frames = {
        "lands late": (1, 15),
        "lands early": (2, 14),
        "ends early": (3, 29),
        "ends late": (4, 30),
        "a pixel aside": (5, r"\d+"),
        "missing": (6, r"\d+"),
    }
    for cell, frame in worst_frames.values():
        name = f"collage 1 cell {cell}"
        one = [each for each in whole.windows if each.name == name]
        where = rf"dB, under 50, in {name}, frame {frame}"
        said = rf"window brightness: \S+ {where}; window colour: .*{name}.*; frame: "
        with pytest.raises(AssertionError, match=said):
            assert_as_close(whole._replace(windows=one), faulty)
    unlike = whole.brightness != faulty.brightness
    for each in whole.windows:
        unlike[each.frame, each.top : each.bottom, each.left : each.right] = False
    assert not unlike.any(), "a window was drawn outside the place it is looked for"


def test_a_frame_full_of_the_largest_pictures_looks_as_it_did(
    folder, tmp_path, monkeypatch
):
    FolderSettings(presets={"draft": {"long_edge": 1280}}).save(
        folder.state / "folder.json"
    )
    width = 2 * collage.ONE_PICTURE_UP_TO_SHARE_OF_FRAME
    cells = [
        window(NOISE, (column + 0.5) * width, y, width=width, height=0.5)
        for y in (0.25, 0.75)
        for column in range(round(1 / width))
    ]
    full = collage_of(*cells, background=None)
    assert_same_windows(folder, edit(full), monkeypatch, tmp_path)
