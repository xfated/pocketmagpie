import json
import shutil

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, save_fake_cutouts, song_and_lengths

from pocketmagpie.cutouts import Of
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.scene_sharpness import _spread
from pocketmagpie.state import FolderSettings, open_folder

HEIGHT = 640
SHARP, OTHER_SHARP, SOFTLY_FILMED, FLAT = "c001", "c002", "c003", "c004"
BOX = {"x": 0.5, "y": 0.5, "width": 0.6, "height": 0.6}
BLUR = 4
SOFT = BLUR / HEIGHT


def blocks(seed, size=(640, 360), edge=40):
    high, wide = size
    count = high // edge, wide // edge
    levels = np.random.default_rng(seed).integers(20, 235, count)
    return cv2.resize(
        levels.astype(np.uint8), (wide, high), interpolation=cv2.INTER_NEAREST
    )


def twigs():
    picture = np.full((640, 360), 200, np.uint8)
    for x, y, along in np.random.default_rng(2).integers(0, 640, (300, 3)):
        cv2.line(picture, (int(x), int(y)), (int(along), int(y) + 60), 40, 1)
    return picture


@pytest.mark.parametrize("draw", [lambda: blocks(1), twigs], ids=["edges", "lines"])
@pytest.mark.parametrize("blur", [2, 4, 6])
def test_the_spread_of_edges_is_the_blur_also_for_thin_lines(draw, blur):
    softened = cv2.GaussianBlur(draw(), (0, 0), blur)
    everywhere = np.ones(softened.shape, bool)
    assert _spread(softened, everywhere) == pytest.approx(blur, rel=0.3)


def test_one_sharp_horizon_reads_as_sharp():
    picture = np.full((640, 360), 60, np.uint8)
    picture[320:] = 180
    assert _spread(picture, np.ones(picture.shape, bool)) < 1.5


def test_one_small_glint_does_not_hide_the_rest():
    dull = blocks(1, (400, 200)) // 6 + 60
    glint = dull.copy()
    glint[190:202, 90:102] = 255
    plain, with_glint = (
        _spread(cv2.GaussianBlur(each, (0, 0), 3), np.ones(each.shape, bool))
        for each in (dull, glint)
    )
    assert with_glint == pytest.approx(plain, abs=0.7)


def test_a_very_soft_picture_is_read_at_a_smaller_size():
    softened = cv2.GaussianBlur(blocks(1, (1920, 1080), 240), (0, 0), 20)
    found = _spread(softened, np.ones(softened.shape, bool))
    assert found == pytest.approx(20, rel=0.25)


@pytest.fixture(scope="module")
def clips(shared_template):
    def build(made):
        soft = cv2.GaussianBlur(blocks(3), (0, 0), BLUR)
        pictures = blocks(1), blocks(2), soft, np.full((640, 360), 128, np.uint8)
        for name, picture in zip("abcd", pictures, strict=True):
            raw = made / f"{name}.gray"
            raw.write_bytes(picture.tobytes() * 60)
            size = ("-f", "rawvideo", "-pix_fmt", "gray", "-s", "360x640", "-r", 30)
            encoded = ("-crf", 8, "-pix_fmt", "yuv420p", made / f"{name}.mp4")
            ffmpeg(*size, "-i", raw, *encoded)
            raw.unlink()
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": HEIGHT}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda _: ([1], [1]))
            song_and_lengths(folder)

    return shared_template("scene_sharpness", build)


@pytest.fixture
def folder(tmp_path, clips):
    return open_folder(shutil.copytree(clips, tmp_path / "Trip"))


def lay(over, soft=0, **more):
    clip = {"clip": over, "in": 0, "until": 1}
    laid = {"clip": SHARP, "in": 0, "from": 0.2, "to": 0.8, "box": BOX | {"soft": soft}}
    pmag("build", json.dumps({"clips": [clip], "insets": [laid | more]}))


def measured():
    return pmag("scene-sharpness", 1)


def test_a_sharp_inset_over_a_soft_shot_gets_its_softness(folder):
    lay(SOFTLY_FILMED)
    found = measured()
    assert (found["inset"], found["clip"], found["over"]) == (1, SHARP, [1])
    assert found["verdict"] == "too sharp"
    assert found["soft"] == pytest.approx(SOFT, rel=0.3)


def test_its_own_soft_flash_and_shadow_do_not_count(folder):
    lay(SOFTLY_FILMED)
    plain = measured()
    lay(SOFTLY_FILMED, soft=0.02, flash={"seconds": 0.6}, shadow={})
    assert measured() == plain


def test_a_printed_inset_is_measured_where_its_paper_lies(folder):
    lay(SOFTLY_FILMED, print={})
    assert measured()["clip"] == SHARP


def test_two_sharp_pictures_need_nothing(folder):
    lay(OTHER_SHARP)
    found = measured()
    assert (found["verdict"], found["soft"]) == ("alike", 0)


def test_an_inset_softer_than_its_shot_is_named_and_gets_no_soft(folder):
    lay(OTHER_SHARP, box=BOX | {"width": 4, "height": 4})
    found = measured()
    assert (found["verdict"], found["soft"]) == ("too soft", 0)


def test_a_collage_over_the_inset_does_not_count(folder):
    lay(SOFTLY_FILMED)
    alone = measured()
    cell = {"clip": FLAT, "in": 0}
    collage = {"from": 0, "to": 1, "columns": 1, "rows": 2, "cells": [cell, cell]}
    pmag("build", json.dumps({"collages": [collage]}))
    assert measured() == alone


def test_a_shot_without_edges_is_refused_with_a_fix(folder):
    lay(FLAT)
    assert "too few clear edges" in fails("scene-sharpness", 1)


def test_an_inset_that_shows_no_footage_is_refused(folder):
    lay(OTHER_SHARP, fill="white")
    assert "without fill or paint" in fails("scene-sharpness", 1)


@pytest.mark.parametrize(
    "fixed",
    [
        {"window": True},
        {
            "matte": {"matte": "shape", "settings": {"shape": "circle"}},
            "matte_over": "frame",
        },
    ],
    ids=["window", "matte over frame"],
)
def test_an_inset_that_cannot_be_soft_is_refused(folder, fixed):
    lay(OTHER_SHARP, **fixed)
    assert "soft is not allowed" in fails("scene-sharpness", 1)


def test_an_inset_that_lies_over_another_is_measured_with_it_in_place(folder):
    middle, size = (0.5, 0.5), (640, 360)
    person = np.zeros(size, bool)
    person[160:480, 90:270] = True
    save_fake_cutouts(folder, SHARP, 0, 0.6, Of.things, middle, size, lambda _: person)
    piece = {"at": middle, "of": "things", "lands": 0.2}
    cut_out = {"matte": "subject", "settings": {"pieces": [piece]}}
    lay(SOFTLY_FILMED, matte=cut_out)
    [held] = pmag("build")["insets"]
    line = {"matte": "string", "settings": {"over": {"inset": 1}}}
    whole = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    over = {"clip": SHARP, "in": 0, "from": 0.2, "to": 0.8, "matte": line, "box": whole}
    pmag("build", json.dumps({"insets": [held, over]}))
    assert pmag("scene-sharpness", 2)["inset"] == 2
