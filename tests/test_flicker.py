import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import CLICKS, ffmpeg, pmag
from test_steady import needs_vidstab
from typer.testing import CliRunner

from pocketmagpie import flicker, render
from pocketmagpie.cli import app
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library, scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.timing import MeanOfPictures
from pocketmagpie.tools import run_tool

WIDTH, HEIGHT, CLIP_FPS, REEL_FPS = 180, 320, 60, 30
LAMP_ROWS = slice(20, 100)
BLOCK_ROWS = slice(180, 260)
PIXELS_A_PICTURE = 1
MISSING_PICTURES = (40, 70)


HLG = "setparams=range=tv:color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc"
NORMAL = "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"


def lamp_clip(
    path,
    lamp=100,
    labels=NORMAL,
    pixels="yuv420p",
    fps=CLIP_FPS,
    kept="1",
    wall_moves=0,
):
    # Each row is read a little later than the one above, as a phone's camera does.
    pulse = f"130+90*cos(2*PI*({lamp}*N/{fps}+Y/{HEIGHT}))"
    lamps = f"between(Y,{LAMP_ROWS.start},{LAMP_ROWS.stop})"
    block = f"between(Y,{BLOCK_ROWS.start},{BLOCK_ROWS.stop})*lt(X,20+N*{PIXELS_A_PICTURE * CLIP_FPS / fps})"
    wall = f"40+60*gt(sin(floor(X/9)*12.9+floor((Y+N*{wall_moves})/9)*78.2),0.3)*not(between(Y,178,262))"
    light = f"if({lamps},{pulse},if({block},220,{wall}))"
    source = f"color=s={WIDTH}x{HEIGHT}:r={fps},format=gray,geq=lum='{light}'"
    source += f",format={pixels},{labels}"
    ffmpeg(
        *("-f", "lavfi", "-i", source, "-t", 2, "-vf", f"select='{kept}'"),
        *("-fps_mode", "vfr", "-crf", 10),
        path,
    )


def brightening_clip_with_a_gap(path):
    source = f"color=s={WIDTH}x{HEIGHT}:r={CLIP_FPS},format=gray,geq=lum='16+2*N'"
    source += f",format=yuv420p,{NORMAL}"
    missing = "select='not(between(n,{},{}))'".format(*MISSING_PICTURES)
    ffmpeg(
        *("-f", "lavfi", "-i", source, "-frames:v", 100, "-vf", missing),
        *("-fps_mode", "vfr", "-video_track_timescale", 600, "-crf", 4),
        path,
    )


@pytest.fixture(scope="module")
def lamps(shared_template, tmp_path_factory):
    def build(made):
        lamp_clip(made / "a-flickering.mp4")
        lamp_clip(made / "b-in-step.mp4", lamp=120)
        lamp_clip(made / "c-hdr.mp4", labels=HLG, pixels="yuv420p10le")
        lamp_clip(made / "d-slow-motion.mp4", lamp=120, fps=240)
        brightening_clip_with_a_gap(made / "e-brightening.mov")
        lamp_clip(made / "f-skipping.mp4", fps=240, kept="mod(n,30)")
        lamp_clip(made / "g-too-many-pictures.mp4", fps=500)
        lamp_clip(made / "h-tilting.mp4", wall_moves=5)
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": HEIGHT}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)

    return shared_template("flicker", build)


@pytest.fixture
def folder(tmp_path, monkeypatch, lamps):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    folder = open_folder(shutil.copytree(lamps, tmp_path / "Lamps"))
    pmag("song", CLICKS)
    lengths = {file.id: file.video.duration for file in library(folder).files}
    (folder.analysis / "shots.json").write_text(
        json.dumps({"shots": [], "lengths": lengths})
    )
    pmag("set", "look.preset=null")
    return folder


def shot(until=1, **more):
    return {"clip": "c001", "in": 0.3, "until": until, **more}


def rendered(*clips, kind="draft", **more):
    pmag("build", json.dumps({"clips": list(clips), **more}))
    [video] = pmag("render", f"--{kind}")["files"]
    raw = run_tool(
        *("ffmpeg", "-i", Path(video), "-vf", f"scale={WIDTH}:{HEIGHT}:flags=area"),
        *("-pix_fmt", "gray", "-f", "rawvideo"),
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH).astype(float)


def pulsing(frames, rows=LAMP_ROWS):
    return frames[:, rows, 40:140].mean(axis=2).std(axis=0).mean()


def block_edges(frames):
    row = (BLOCK_ROWS.start + BLOCK_ROWS.stop) // 2
    return np.array([np.count_nonzero(frame[row] > 130) for frame in frames])


@pytest.mark.parametrize("kind", ["draft", "final"])
def test_a_flickering_lamp_is_even_from_the_first_frame_to_the_last(folder, kind):
    filmed = rendered(shot(remove_flicker="off"), kind=kind)
    even = rendered(shot(), kind=kind)
    assert pulsing(filmed) > 30
    assert pulsing(even) < 3
    assert len(even) == len(filmed) == REEL_FPS


def test_an_evened_hdr_final_keeps_its_colours(folder):
    filmed = rendered(shot(clip="c003", remove_flicker="off"), kind="final")
    even = rendered(shot(clip="c003"), kind="final")
    assert pulsing(even) < 4
    around = np.s_[1:, 110:170]
    assert np.abs(even[around] - filmed[around]).mean() < 1


def test_evening_keeps_moving_things_at_their_time(folder):
    filmed = block_edges(rendered(shot(remove_flicker="off")))
    even = block_edges(rendered(shot()))
    assert np.abs(even[1:] - filmed[1:]).max() <= PIXELS_A_PICTURE


@pytest.mark.parametrize(
    "how",
    [
        {"reverse": True},
        {"speed": 0.25},
        {"speed": 1.5},
        {"steady": {"smoothing": 1, "edges": "black"}},
    ],
    ids=["reverse", "slow", "fast", "steady"],
)
def test_a_lamp_is_even_however_the_shot_is_played(folder, how):
    assert pulsing(rendered(shot(**how))) < 4


def test_a_frozen_lamp_has_no_dark_bands(folder):
    [filmed, even] = [
        rendered(shot(freeze=True, remove_flicker=how))[5, LAMP_ROWS, 40:140]
        for how in ("off", "auto")
    ]
    assert filmed.mean(axis=1).std() > 30
    assert even.mean(axis=1).std() < 4


def test_a_shot_that_ends_with_its_clip_keeps_every_frame(folder):
    length = library(folder).files[0].video.duration
    even = rendered({"clip": "c001", "in": length - 1, "until": 1})
    assert len(even) == REEL_FPS
    assert pulsing(even) < 3


def test_an_inset_and_a_collage_cell_are_evened_too(folder):
    box = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    inset = {"clip": "c001", "in": 0.3, "from": 0, "to": 0.5, "box": box}
    cell = {"clip": "c001", "in": 0.3}
    collage = {"from": 0.5, "to": 1, "columns": 1, "rows": 1, "cells": [cell]}
    frames = rendered(shot(clip="c002"), insets=[inset], collages=[collage])
    assert pulsing(frames[:15]) < 3
    assert pulsing(frames[16:]) < 3
    off = rendered(shot(clip="c002"), insets=[inset | {"remove_flicker": "off"}])
    assert pulsing(off[:15]) > 30


def test_seconds_even_a_shot_that_auto_leaves_and_are_printed_back(folder):
    given = shot(clip="c002", speed=0.5)

    def grey_beside_the_block(frames):
        edge = frames[5, 200:240].mean(axis=0)
        return np.count_nonzero((edge > 60) & (edge < 200))

    filmed = rendered(given)
    averaged = rendered(given | {"remove_flicker": 0.1})
    assert grey_beside_the_block(averaged) >= grey_beside_the_block(filmed) + 3
    assert pmag("build")["clips"][0]["remove_flicker"] == 0.1


@pytest.mark.parametrize("more", [{}, {"steady": {"smoothing": 1, "edges": "black"}}])
def test_a_long_mean_moves_from_the_first_frame(folder, more):
    edges = block_edges(rendered(shot(remove_flicker=0.25, **more)))
    assert np.diff(edges[:8]).min() >= 1


@pytest.mark.parametrize(
    ("clip", "lamp", "pictures"),
    [("c004", 120, 2), ("c006", 100, 5)],
    ids=["every picture", "skipped pictures"],
)
def test_a_final_of_slow_motion_loses_flicker_that_its_proxy_never_shows(
    folder, clip, lamp, pictures
):
    slowed = shot(clip=clip, speed=0.6)
    assert pulsing(rendered(slowed | {"remove_flicker": "off"}, kind="final")) > 30
    assert pulsing(rendered(slowed, kind="final")) < 8
    found = pmag("flicker", clip)
    assert (found["lamp"], found["pictures"]) == (lamp, pictures)


@pytest.mark.parametrize("clip", ["c001", "c003"], ids=["normal", "hdr"])
@pytest.mark.parametrize(
    "more",
    [{}, pytest.param({"steady": {"hold": 0.4}}, marks=needs_vidstab)],
    ids=["plain", "held"],
)
def test_a_slowed_final_keeps_its_brightness(folder, clip, more):
    slowed = shot(clip=clip, speed=0.25, **more)
    filmed = rendered(slowed | {"remove_flicker": "off"}, kind="final")
    even = rendered(slowed, kind="final")
    beside = np.s_[:, 270:310, 40:140]
    assert abs(even[beside].mean() - filmed[beside].mean()) < 1
    assert pulsing(even) < 4


@pytest.mark.parametrize(("seconds", "pictures_off"), [(0.05, 1), (0.25, 2.1)])
@pytest.mark.parametrize(
    "start",
    [0, 0.6, 0.9],
    ids=["first picture", "just before missing pictures", "in missing pictures"],
)
def test_a_final_shows_the_moment_that_was_asked_for(
    folder, start, seconds, pictures_off
):
    [filmed, even] = [
        rendered(
            shot(clip="c005", **{"in": start}, remove_flicker=how), kind="final"
        ).mean(axis=(1, 2))[:5]
        for how in ("off", seconds)
    ]
    grey_levels_a_picture = 2.4
    assert np.abs(even - filmed).max() < pictures_off * grey_levels_a_picture


def test_a_frozen_picture_is_the_one_at_its_time(folder):
    [filmed, even] = [
        block_edges(rendered(shot(freeze=True, remove_flicker=how)))[0]
        for how in ("off", 0.25)
    ]
    assert abs(even - filmed) <= 1


def test_the_pictures_of_a_mean_count_for_the_memory_a_render_needs():
    size = (3840, 2160)
    [few, many] = [
        render.memory_needed([size], [MeanOfPictures(n, 60, "", 0, 1).filters(0)])
        for n in (3, 15)
    ]
    assert many - few > 0.4 * 1024**3


def test_the_command_tells_what_flickers_and_what_auto_does(folder):
    found = pmag("flicker", "c001")
    assert (found["lamp"], found["pictures"], found["looked"]) == (100, 3, True)
    assert found["share"] == pytest.approx(80 / HEIGHT, abs=0.03)
    in_step = pmag("flicker", "c002", "--end", "1")
    assert (in_step["lamp"], in_step["pictures"], in_step["end"]) == (None, None, 1)
    assert found["edges_kept"] > flicker.LEAST_EDGES_KEPT
    text = CliRunner().invoke(app, ["flicker", "c001"]).stdout
    assert "100 times a second" in text and "mean of 3" in text
    assert "isn't a clip" in CliRunner().invoke(app, ["flicker", "c9"]).stderr


def test_a_lamp_in_a_fast_tilt_is_left_because_a_mean_would_show_the_wall_twice(folder):
    found = pmag("flicker", "c008")
    assert (found["lamp"], found["pictures"]) == (100, None)
    assert "moves too much" in CliRunner().invoke(app, ["flicker", "c008"]).stdout
    filmed = rendered(shot(clip="c008", remove_flicker="off"))
    assert np.array_equal(rendered(shot(clip="c008")), filmed)


def test_a_clip_of_too_many_pictures_a_second_cant_fill_the_memory(folder, monkeypatch):
    monkeypatch.setattr(flicker, "_measured", None)
    assert pmag("flicker", "c007")["looked"] is False
    file = library(folder).files[6]
    [auto, longest] = [
        flicker.mean_of_pictures(folder, file, 0, 1, True, how)
        for how in ("auto", 0.25)
    ]
    assert auto is None
    assert longest.pictures <= 63


@pytest.mark.parametrize("clip", ["c001", "c004"])
def test_a_draft_evens_a_lamp_without_the_original(folder, clip):
    (folder.root / library(folder).files[int(clip[1:]) - 1].path).unlink()
    assert pulsing(rendered(shot(clip=clip))) < 2


def test_flicker_is_looked_for_once_for_the_same_seconds(folder, monkeypatch):
    file = library(folder).files[0]
    first = flicker.flicker_in(folder, file, 0.3, 1.2, 60)
    monkeypatch.setattr(flicker, "run_tool", None)
    assert flicker.flicker_in(folder, file, 0.6, 1.9, 60) == first


@pytest.mark.parametrize(
    ("lamp", "fps", "pictures"),
    [
        (100, 60, 3),
        (100, 59.94, 3),
        (100, 120, 6),
        (100, 240, 5),
        (120, 50, 3),
        (120, 60, None),
        (100, 50, None),
        (100, 30, None),
        (100, 24, None),
    ],
)
def test_the_fewest_pictures_that_even_a_lamp_in_a_short_time(lamp, fps, pictures):
    assert flicker.pictures_to_even(lamp, fps) == pictures


def pictures_of(change, fps=60):
    across = np.arange(120)
    rows = [np.tile(change(n, across), (40, 1)) for n in range(fps)]
    return np.array(rows, np.float32)


def test_moving_things_are_not_taken_for_a_lamp():
    def stripes(n, across):
        return 128 + 100 * np.sign(np.sin((across + 2.7 * n) / 3))

    def blinking(n, across):
        return np.full(len(across), 200 if n % 20 < 10 else 40)

    for change in (stripes, blinking):
        share = flicker.pulsing_pixels(pictures_of(change), 60, 100).mean()
        assert share < flicker.SHARE_OF_THE_PICTURE


def passing_leaves(pixels_a_picture, pictures=60):
    leaves = np.random.default_rng(3).normal(0, 60, (200, 1200))
    leaves = (leaves[:, 2:] + leaves[:, 1:-1] + leaves[:, :-2]) / 2 + 128
    starts = [round(n * pixels_a_picture) for n in range(pictures)]
    moved = [leaves[:, start : start + 300] for start in starts]
    return np.array(moved, np.float32)


@pytest.mark.parametrize("pixels_a_picture", [3.7, 9.3, 14.1])
def test_leaves_that_pass_the_camera_are_not_taken_for_a_lamp(pixels_a_picture):
    pictures = passing_leaves(pixels_a_picture)
    share = flicker.pulsing_pixels(pictures, 60, 100).mean()
    assert share < flicker.SHARE_OF_THE_PICTURE / 4


def sensor_noise(levels):
    noise = np.random.default_rng(4).normal(0, levels, (60, 200, 300))
    return noise.astype(np.float32)


def pulse(lamp, fps, lit):
    turns = lamp * np.arange(fps) / fps
    return ((turns % 1) < lit).astype(np.float32)[:, None, None]


def edges_kept(pictures):
    return flicker.edges_kept(pictures, 60, 100, 3)


def in_a_room_with_a_lamp(pictures, weakest, lit=None):
    read_at = np.arange(60)[:, None] / 60 + np.arange(200) * 0.014 / 200
    turns = 100 * read_at
    light = (np.cos(2 * np.pi * turns) + 1) / 2 if lit is None else turns % 1 < lit
    shown = pictures * (weakest + (1 - weakest) * light)[:, :, None] + sensor_noise(1.5)
    return shown.clip(0, 255).round().astype(np.float32)


def test_a_mean_loses_the_edges_of_what_moves():
    limit = flicker.LEAST_EDGES_KEPT
    assert edges_kept(passing_leaves(5)) < 0.5
    assert edges_kept(passing_leaves(1.6)) < limit
    soft_leaves = 100 + (passing_leaves(5) - 128) / 5
    assert edges_kept(in_a_room_with_a_lamp(soft_leaves, 0.4)) < limit


def test_noise_and_strong_lamps_are_not_taken_for_movement():
    leaves = passing_leaves(0)
    dark = 26 + sensor_noise(2.5)
    flashing = in_a_room_with_a_lamp(leaves, 0.02, lit=0.4)
    sign = np.full_like(leaves, 20)
    sign[:, :80, :120] = flashing[:, :80, :120]
    stills = (leaves + sensor_noise(3), dark, flashing, sign)
    for still in (*stills, np.zeros_like(leaves)):
        assert edges_kept(still) > flicker.LEAST_EDGES_KEPT


def test_the_second_that_moves_most_decides(folder, monkeypatch):
    moving, still = passing_leaves(5), passing_leaves(0)
    monkeypatch.setattr(flicker, "_pictures", lambda *_: iter([still, moving, still]))
    found = flicker._measured(folder, None, 0, 3, 60)
    assert found.edges_kept == pytest.approx(edges_kept(moving), abs=0.001)


def test_every_rate_leaves_paces_to_compare_a_lamp_with():
    nothing = np.zeros((250, 1, 1), np.float32)
    for fps in np.arange(24, 250, 0.1):
        for lamp in flicker.LAMPS:
            assert not flicker.pulsing_pixels(nothing, fps, lamp).any()


@pytest.mark.parametrize("lit", [0.2, 0.8])
def test_a_lamp_that_is_lit_for_a_short_time_is_found_in_a_clip_of_50_fps(lit):
    lamps = 100 + 80 * pulse(120.3, 50, lit) + np.zeros((1, 40, 60), np.float32)
    assert flicker.pulsing_pixels(lamps, 50, 120).mean() > 0.9
