import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import ffmpeg, pmag, song_and_lengths

from pocketmagpie import render, shrunk_copies
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder
from pocketmagpie.tools import run_tool

SIX_K, FOUR_K, FULL_HD = (6240, 4160), (3840, 2160), (1080, 1920)


def scene(*shown):
    chains = [
        f"[{number}:V:0]settb=AVTB,fps=30.0:start_time=0,"
        f"zscale=w={width}:h={height}:filter=lanczos,format=gbrp[{number}]"
        for number, (width, height) in enumerate(shown)
    ]
    return ["-filter_complex", ";".join(chains), "-frames:v", "12"]


@pytest.mark.parametrize(
    ("clips", "shown", "copied"),
    [
        ([SIX_K, SIX_K], [FULL_HD, FULL_HD], [0, 1]),
        ([SIX_K, SIX_K], [SIX_K, FULL_HD], [1]),
        ([FOUR_K, SIX_K, SIX_K], [FULL_HD] * 3, [1, 2, 0]),
        ([FOUR_K] * 4, [FULL_HD] * 4, []),
        ([SIX_K, SIX_K], [FULL_HD], []),
    ],
    ids=[
        "large clips",
        "one shown whole",
        "largest first",
        "small enough",
        "one not shown",
    ],
)
def test_only_a_scene_with_several_large_clips_is_drawn_from_copies(
    clips, shown, copied
):
    copies = shrunk_copies.copies_worth_making(
        [shrunk_copies.ClipRead(size, None) for size in clips], scene(*shown)
    )
    assert [each.number for each in copies] == copied


def test_copies_made_at_once_share_the_free_disk(tmp_path, monkeypatch):
    free = shrunk_copies.BYTES_LEFT_FREE + 100
    disk = SimpleNamespace(free=free)
    monkeypatch.setattr(shrunk_copies.shutil, "disk_usage", lambda folder: disk)
    room = shrunk_copies.RoomOnDisk()
    with room.promised(tmp_path, 60) as first, room.promised(tmp_path, 60) as second:
        assert (first, second) == (True, False)
    with room.promised(tmp_path, 60) as alone:
        assert alone


@pytest.fixture(params=["tv", "pc"])
def folder(request, tmp_path, monkeypatch):
    monkeypatch.setattr("pocketmagpie.presets.HARDWARE", False)
    trip = tmp_path / "Colours"
    trip.mkdir()
    source = "testsrc2=s=320x180:r=24:d=2"
    levels = f"scale=out_range={request.param}:out_color_matrix=bt709,format=yuv420p"
    tags = ["-color_range", request.param, "-colorspace", "bt709"]
    clip = trip / "colours.mp4"
    ffmpeg("-f", "lavfi", "-i", source, "-vf", levels, *tags, clip)
    folder = open_folder(trip)
    scan(folder)
    pmag("proxies")
    song_and_lengths(folder)
    return folder


def pictures_of_the_final():
    [video] = pmag("render", "--final")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8)


def test_a_scene_drawn_from_copies_is_the_same_to_the_pixel(folder, monkeypatch):
    def inset(x, **more):
        box = {"x": x, "y": 0.5, "width": 0.3, "height": 0.3}
        return {"clip": "c001", "in": 1.02, "from": 0, "to": 0.3, "box": box, **more}

    zoom = {"scale": [{"at": 0, "value": 1}, {"at": 0.3, "value": 2}]}
    growing = inset(0.5)
    growing["box"] |= zoom
    kept_open = inset(0.2, speed=0.5)
    insets = [kept_open, inset(0.2, freeze=True), growing, inset(0.8, speed=2)]
    clips = [{"clip": "c001", "in": 0.3, "until": 1}]
    pmag("build", json.dumps({"clips": clips, "insets": insets}))
    from_the_clips = pictures_of_the_final()

    monkeypatch.setattr(shrunk_copies, "MOST_PIXELS_READ_AT_ONCE", 0)
    monkeypatch.setattr(shrunk_copies, "TIMES_LARGER_THAN_SHOWN", 0)
    copied, save_pictures = [], render._save_pictures

    def spy(folder, video, *how, **more):
        copied.append(video)
        save_pictures(folder, video, *how, **more)

    monkeypatch.setattr(render, "_save_pictures", spy)
    [segment] = (folder.state / "cache/segments").iterdir()
    segment.unlink()
    monkeypatch.setattr(shrunk_copies, "BYTES_LEFT_FREE", math.inf)
    assert np.array_equal(pictures_of_the_final(), from_the_clips)
    assert not copied

    segment.unlink()
    monkeypatch.setattr(shrunk_copies, "BYTES_LEFT_FREE", 0)
    assert np.array_equal(pictures_of_the_final(), from_the_clips)
    assert len(copied) == 4
    assert not any(video.exists() for video in copied)
