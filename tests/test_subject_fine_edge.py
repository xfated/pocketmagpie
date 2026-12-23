import shutil

import numpy as np
import pytest
from helpers import ffmpeg, save_fake_cutouts

from pocketmagpie.cutouts import Of, guided_edge, rounded, smooth_edged
from pocketmagpie.effects.base import Mask, drawn_matte
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.transitions.base import Source

FPS = 30
FRAMES = 6
WIDE, HIGH = 720, 1280
CUT_WIDE, CUT_HIGH = 360, 640
LEFT, TOP, BOX_WIDE, BOX_HIGH = 120, 400, 240, 400
STEP = 24
GROWN_BY = 1
SLOTS = 3
AT = (0.3, 0.45)


@pytest.fixture(scope="module")
def walk(shared_template):
    def build(made):
        look = (
            f"color=c=0x303030:s={WIDE}x{HIGH}:r={FPS}[back];"
            f"color=c=0xd0d0d0:s={BOX_WIDE}x{BOX_HIGH}:r={FPS}[box];"
            f"[back][box]overlay=x='{LEFT}+{STEP}*round(t*{FPS})':y={TOP},format=yuv420p"
        )
        ffmpeg("-f", "lavfi", "-i", look, "-frames:v", FRAMES, made / "walk.mp4")
        folder = open_folder(made)
        scan(folder)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)

    return shared_template("walking_grey_box", build)


@pytest.fixture
def folder(tmp_path, walk):
    return open_folder(shutil.copytree(walk, tmp_path / "Trip"))


def grown_cut_out(frame):
    left = (LEFT + STEP * frame) // 2
    area = np.zeros((CUT_HIGH, CUT_WIDE), bool)
    area[
        TOP // 2 - GROWN_BY : (TOP + BOX_HIGH) // 2 + GROWN_BY,
        left - GROWN_BY : left + BOX_WIDE // 2 + GROWN_BY,
    ] = True
    return area


def the_box(frame):
    left = LEFT + STEP * frame
    area = np.zeros((HIGH, WIDE))
    area[TOP : TOP + BOX_HIGH, left : left + BOX_WIDE] = 255
    return area


def mattes(folder, *, clip_in=0.0, freeze=False, **settings):
    piece = {"at": list(AT), "lands": 0}
    mask = Mask(matte="subject", settings={"pieces": [piece], **settings})
    frames = SLOTS
    length = 1 if freeze else SLOTS
    start, end = rounded(clip_in), rounded(clip_in + length / FPS)
    shape = (CUT_HIGH, CUT_WIDE)
    save_fake_cutouts(folder, "c001", start, end, Of.things, AT, shape, grown_cut_out)
    source = Source(folder, "c001", clip_in, freeze, 0, frames, 0)
    drawn = drawn_matte(mask, (CUT_WIDE, CUT_HIGH), FPS, frames, folder.state, source)
    out = folder.root.parent / "matte.gray"
    ffmpeg("-y", "-f", "lavfi", "-i", drawn, "-pix_fmt", "gray", "-f", "rawvideo", out)
    raw = out.read_bytes()
    high, wide = (
        (HIGH, WIDE) if len(raw) == frames * WIDE * HIGH else (CUT_HIGH, CUT_WIDE)
    )
    return np.frombuffer(raw, np.uint8).reshape(frames, high, wide)


def off_by(matte, frame):
    return np.abs(matte - the_box(frame)).sum() / 255


ONE_GROWN_PIXEL_EACH_SIDE = 2 * (BOX_WIDE + BOX_HIGH) * GROWN_BY


def test_the_edge_of_a_grown_cut_out_is_drawn_back_onto_the_real_edge(folder):
    fine = mattes(folder)[0]
    plain = mattes(folder, fine=False)[0]
    plain_at_full_size = plain.repeat(2, axis=0).repeat(2, axis=1)
    assert off_by(fine, 0) < 0.5 * off_by(plain_at_full_size, 0)


def test_away_from_the_edge_the_fine_matte_is_exactly_black_and_white(folder):
    fine = mattes(folder)[0]
    far = 16
    inside = fine[TOP + far : TOP + BOX_HIGH - far, LEFT + far : LEFT + BOX_WIDE - far]
    outside = fine.copy()
    outside[TOP - far : TOP + BOX_HIGH + far, LEFT - far : LEFT + BOX_WIDE + far] = 0
    assert inside.min() == 255
    assert outside.max() == 0


def test_a_moving_object_is_guided_by_the_frame_each_slot_shows(folder):
    for frame, matte in enumerate(mattes(folder, clip_in=1 / FPS), 1):
        assert off_by(matte, frame) < ONE_GROWN_PIXEL_EACH_SIDE


def test_a_frozen_inset_is_guided_by_the_frame_it_holds(folder):
    for matte in mattes(folder, clip_in=3 / FPS, freeze=True):
        assert off_by(matte, 3) < ONE_GROWN_PIXEL_EACH_SIDE


def test_a_thin_pole_keeps_its_width():
    pole = slice(WIDE // 2, WIDE // 2 + 4)
    cut_out = np.zeros((HIGH, WIDE), np.uint8)
    cut_out[TOP : TOP + BOX_HIGH, pole] = 255
    picture = np.full((HIGH, WIDE, 3), 0x30, np.uint8)
    picture[cut_out > 0] = 0xD0
    drawn = guided_edge(smooth_edged(cut_out), picture)
    across = drawn[TOP + BOX_HIGH // 2].astype(float)
    assert abs(across.sum() / 255 - 4) < 0.5


def test_a_grown_matte_keeps_the_plain_edge(folder):
    assert np.array_equal(
        mattes(folder, dilate=0.01), mattes(folder, dilate=0.01, fine=False)
    )


def test_fine_is_saved_only_when_it_is_turned_off():
    pieces = [{"at": list(AT), "lands": 0}]
    assert "fine" not in Mask(matte="subject", settings={"pieces": pieces}).settings
    off = Mask(matte="subject", settings={"pieces": pieces, "fine": False})
    assert off.settings["fine"] is False


def test_a_proxy_smaller_than_the_matte_still_guides_it(folder):
    FolderSettings(presets={"proxy": {"long_edge": HIGH // 4}}).save(
        folder.state / "folder.json"
    )
    make_proxies(folder)
    matte = mattes(folder)
    assert matte.shape == (SLOTS, CUT_HIGH, CUT_WIDE)
    assert matte[0, (TOP + BOX_HIGH // 2) // 2, (LEFT + BOX_WIDE // 2) // 2] == 255
    assert matte[0, 0, 0] == 0
