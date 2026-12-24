import json
import shutil

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, song_and_lengths

from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.scene_sharpness import _spread
from pocketmagpie.state import FolderSettings, open_folder

HEIGHT = 640
SHARP, OTHER_SHARP, SOFTLY_FILMED, FLAT = "c001", "c002", "c003", "c004"
BOX = {"x": 0.5, "y": 0.5, "width": 0.6, "height": 0.6}
BLUR = 4
SOFT = BLUR / HEIGHT


def blocks(seed, size=(640, 360)):
    high, wide = size
    levels = np.random.default_rng(seed).integers(20, 235, (high // 40, wide // 40))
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
    assert _spread(softened, everywhere) == pytest.approx(blur, rel=0.25)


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


def test_two_sharp_pictures_need_nothing(folder):
    lay(OTHER_SHARP)
    found = measured()
    assert (found["verdict"], found["soft"]) == ("alike", 0)


def test_an_inset_softer_than_its_shot_is_named_and_gets_no_soft(folder):
    lay(OTHER_SHARP, box=BOX | {"width": 4, "height": 4})
    found = measured()
    assert (found["verdict"], found["soft"]) == ("too soft", 0)


def test_a_shot_without_edges_is_refused_with_a_fix(folder):
    lay(FLAT)
    assert "too few clear edges" in fails("scene-sharpness", 1)


def test_an_inset_that_shows_no_footage_is_refused(folder):
    lay(OTHER_SHARP, fill="white")
    assert "without fill or paint" in fails("scene-sharpness", 1)
