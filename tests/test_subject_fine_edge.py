import json
import shutil

import numpy as np
import pytest
from helpers import ffmpeg, pmag, save_fake_cutouts, song_and_lengths

from pocketmagpie import compose
from pocketmagpie.cutouts import Of, rounded, trimmed_and_soft
from pocketmagpie.effects.base import Mask, drawn_matte
from pocketmagpie.mattes.subject import _trimmed_by_piece
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder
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


def mattes(folder, **settings):
    piece = {"at": list(AT), "lands": 0}
    mask = Mask(matte="subject", settings={"pieces": [piece], **settings})
    end = rounded(SLOTS / FPS)
    shape = (CUT_HIGH, CUT_WIDE)
    save_fake_cutouts(folder, "c001", 0, end, Of.things, AT, shape, grown_cut_out)
    source = Source(folder, "c001", 0, False, 0, SLOTS, 0)
    drawn = drawn_matte(mask, (CUT_WIDE, CUT_HIGH), FPS, SLOTS, folder.state, source)
    out = folder.root.parent / "matte.gray"
    ffmpeg("-y", "-f", "lavfi", "-i", drawn, "-pix_fmt", "gray", "-f", "rawvideo", out)
    raw = out.read_bytes()
    return np.frombuffer(raw, np.uint8).reshape(SLOTS, CUT_HIGH, CUT_WIDE)


def test_the_edge_is_trimmed_and_soft_and_the_inside_stays_solid(folder):
    fine, plain = (mattes(folder, **given)[0] for given in ({}, {"fine": False}))
    row = (TOP + BOX_HIGH // 2) // 2
    assert fine.sum() < plain.sum()
    assert np.count_nonzero((fine[row] > 0) & (fine[row] < 255)) > 2
    assert fine[row, (LEFT + BOX_WIDE // 2) // 2] == 255
    assert fine[plain == 0].max() < 40


def test_a_thin_pole_keeps_its_width():
    pole = np.zeros((HIGH, WIDE), np.uint8)
    pole[TOP : TOP + BOX_HIGH, WIDE // 2 : WIDE // 2 + 4] = 255
    assert np.array_equal(trimmed_and_soft(pole, pole), pole)


def test_a_short_spike_is_trimmed_with_the_rest_of_the_edge():
    spiked = np.zeros((HIGH, WIDE), np.uint8)
    spiked[TOP : TOP + BOX_HIGH, LEFT : LEFT + BOX_WIDE] = 255
    spike = (slice(TOP + 100, TOP + 103), slice(LEFT - 8, LEFT))
    spiked[spike] = 255
    assert trimmed_and_soft(spiked, spiked)[spike][:, :-2].max() < 50


def test_a_small_object_keeps_its_thin_parts_and_loses_less_than_a_large_one():
    small = np.zeros((HIGH, WIDE), np.uint8)
    small[600:640, 300:400] = 255
    feather = (slice(618, 621), slice(400, 412))
    small[feather] = 255
    assert trimmed_and_soft(small, small)[feather][1].min() > 200


def test_a_small_piece_keeps_its_thin_parts_when_a_large_one_lands():
    small = np.zeros((HIGH, WIDE), np.uint8)
    small[600:640, 300:400] = 255
    feather = (slice(618, 621), slice(400, 412))
    small[feather] = 255
    large = np.zeros_like(small)
    large[700:1200, 100:600] = 255
    alone = _trimmed_by_piece(small, [small])
    together = _trimmed_by_piece(np.maximum(small, large), [small, large])
    assert np.array_equal(together[:660], alone[:660])


def test_touching_pieces_have_no_seam():
    left, right = (np.zeros((HIGH, WIDE), np.uint8) for _ in range(2))
    left[400:800, 100:300] = 255
    right[400:800, 300:360] = 255
    drawn = _trimmed_by_piece(np.maximum(left, right), [left, right])
    assert drawn[600, 280:320].min() == 255


def test_a_spike_that_grows_longer_does_not_switch_on():
    def shown(length):
        spiked = np.zeros((HIGH, WIDE), np.uint8)
        spiked[TOP : TOP + BOX_HIGH, LEFT : LEFT + BOX_WIDE] = 255
        spiked[TOP + 100 : TOP + 104, LEFT - length : LEFT] = 255
        return int(trimmed_and_soft(spiked, spiked)[TOP + 102, LEFT - 10])

    by_length = [shown(length) for length in range(12, 48)]
    assert by_length[0] < 130 and by_length[-1] == 255
    assert np.abs(np.diff(by_length)).max() < 60


def test_an_object_cut_off_by_the_picture_stays_solid_there():
    half = np.zeros((HIGH, WIDE), np.uint8)
    half[HIGH // 2 :] = 255
    drawn = trimmed_and_soft(half, half)
    assert drawn[-1].min() == 255
    assert drawn[HIGH // 2 + 20 :, 0].min() == 255


def test_a_grown_matte_keeps_the_plain_edge(folder):
    assert np.array_equal(
        mattes(folder, dilate=0.01), mattes(folder, dilate=0.01, fine=False)
    )


def test_fine_is_saved_only_when_it_is_turned_off():
    pieces = [{"at": list(AT), "lands": 0}]
    assert "fine" not in Mask(matte="subject", settings={"pieces": pieces}).settings
    off = Mask(matte="subject", settings={"pieces": pieces, "fine": False})
    assert off.settings["fine"] is False


SIDE = 160
TALL = 1280
ROWS, COLUMNS = np.mgrid[0:SIDE, 0:SIDE]
RED_DISC = np.array([220, 30, 30])
BRIGHT_GREEN = np.array([20, 230, 20])
BLUE_GROUND = np.array([0, 0, 255])
PURPLE = (160, 20, 200)
RADIUS = 30
SOFT_PIXELS = 4


def disc(centre):
    far = np.hypot(COLUMNS - centre, ROWS - SIDE // 2)
    return np.clip((RADIUS - far) / SOFT_PIXELS + 0.5, 0, 1)


def over(ground, colour, alpha):
    mixed = colour * alpha[..., None] + ground * (1 - alpha[..., None])
    return np.round(mixed).astype(np.uint8)


def spread(folder, pictures, alphas):
    return cleaned(
        folder,
        pictures,
        alphas,
        compose.solid_colour_spread(
            "[0:v]format=gbrp", "[1:v]null", TALL, 30000 / 1001, "edge"
        ),
    )


def without_grass(folder, pictures, alphas):
    return cleaned(
        folder,
        pictures,
        alphas,
        compose.without_the_old_place_colour(
            *("[0:v]format=gbrp", "[1:v]null"),
            *((SIDE, SIDE), TALL, 30000 / 1001, "rim"),
        ),
    )


def cleaned(folder, pictures, alphas, graph):
    given = []
    for name, kind, frames in (("p", "rgb24", pictures), ("a", "gray", alphas)):
        (folder / name).write_bytes(np.stack(frames).astype(np.uint8).tobytes())
        given += ["-f", "rawvideo", "-pix_fmt", kind, "-s", f"{SIDE}x{SIDE}"]
        given += ["-r", "30000/1001", "-i", folder / name]
    out = folder / "out.rgb"
    ffmpeg(
        *("-y", *given, "-filter_complex", f"{graph}[v]", "-map", "[v]"),
        *("-fps_mode", "passthrough", "-pix_fmt", "rgb24", "-f", "rawvideo", out),
    )
    return np.fromfile(out, np.uint8).reshape(-1, SIDE, SIDE, 3)


def test_soft_edge_pixels_lose_the_old_background_and_inner_pixels_stay(tmp_path):
    alpha = disc(SIDE // 2)
    picture = over(BRIGHT_GREEN, RED_DISC, alpha)
    [shown] = spread(tmp_path, [picture], [np.round(alpha * 255)])
    edge = (alpha > 0.2) & (alpha < 0.8)
    green = [
        over(BLUE_GROUND, each, alpha)[edge][:, 1].mean() for each in (picture, shown)
    ]
    assert green[1] < 0.3 * green[0]
    inner = disc(SIDE // 2) == 1
    inner &= np.hypot(COLUMNS - SIDE // 2, ROWS - SIDE // 2) < RADIUS - 2 * SOFT_PIXELS
    assert np.array_equal(shown[inner], picture[inner])


@pytest.mark.parametrize("width", [2, 3])
def test_a_thin_part_keeps_its_own_colour(tmp_path, width):
    alpha = disc(SIDE // 4)
    picture = over(BRIGHT_GREEN, RED_DISC, alpha)
    thin = (slice(20, SIDE - 20), slice(SIDE - 30, SIDE - 30 + width))
    picture[thin] = PURPLE
    alpha[thin] = 1
    [shown] = spread(tmp_path, [picture], [np.round(alpha * 255)])
    assert np.abs(shown[thin].astype(int) - PURPLE).max() <= 2


GREY_FUR = np.array([150, 140, 130])
GRASS = np.array([90, 150, 40])
STAINED_FUR = np.array([140, 150, 90])
FROM_THE_MIDDLE = np.hypot(COLUMNS - SIDE // 2, ROWS - SIDE // 2)


def fur_with_a_rim(colour):
    picture = np.full((SIDE, SIDE, 3), GRASS, np.uint8)
    picture[FROM_THE_MIDDLE < RADIUS] = colour
    picture[FROM_THE_MIDDLE < RADIUS - 4] = GREY_FUR
    return picture, (FROM_THE_MIDDLE < RADIUS) * 255


def colour_of_light(pixels):
    return pixels.astype(int).max(axis=-1) - pixels.astype(int).min(axis=-1)


def test_a_solid_rim_loses_the_colour_of_the_old_place(tmp_path):
    picture, alpha = fur_with_a_rim(STAINED_FUR)
    [shown] = without_grass(tmp_path, [picture], [alpha])
    rim = (FROM_THE_MIDDLE < RADIUS - 1) & (FROM_THE_MIDDLE > RADIUS - 3)
    assert colour_of_light(picture[rim]).mean() == 60
    assert colour_of_light(shown[rim]).mean() < 35
    inside = FROM_THE_MIDDLE < RADIUS / 3
    assert np.array_equal(shown[inside], picture[inside])


def test_a_rim_that_leans_away_from_the_old_place_keeps_its_colour(tmp_path):
    picture, alpha = fur_with_a_rim(PURPLE)
    [shown] = without_grass(tmp_path, [picture], [alpha])
    rim = (FROM_THE_MIDDLE < RADIUS - 1) & (FROM_THE_MIDDLE > RADIUS - 3)
    assert np.abs(shown[rim].astype(int) - PURPLE).max() < 6


def test_an_object_in_the_colour_of_its_old_place_keeps_it(tmp_path):
    picture = np.full((SIDE, SIDE, 3), GRASS, np.uint8)
    alpha = (FROM_THE_MIDDLE < RADIUS) * 255
    [shown] = without_grass(tmp_path, [picture], [alpha])
    assert np.abs(shown.astype(int) - picture).max() <= 3


def test_each_frame_takes_the_colour_of_its_own_frame(tmp_path):
    centres = range(40, 40 + 12 * 8, 12)
    colours = [np.array([250, 0, 30 * each]) for each in range(len(centres))]
    alphas = [disc(centre) for centre in centres]
    pictures = [
        over(BRIGHT_GREEN, colour, alpha)
        for colour, alpha in zip(colours, alphas, strict=True)
    ]
    shown = spread(tmp_path, pictures, [np.round(each * 255) for each in alphas])
    assert len(shown) == len(pictures)
    for frame, colour, alpha in zip(shown, colours, alphas, strict=True):
        edge = (alpha > 0.3) & (alpha < 0.7)
        assert np.abs(frame[edge].astype(int) - colour).mean(axis=0).max() < 12


@pytest.mark.parametrize(
    ("settings", "shape_of_edge", "extra", "cleaned"),
    [
        ({}, {}, {}, True),
        ({"fine": False}, {}, {}, False),
        ({"dilate": 0.01}, {}, {}, False),
        ({}, {}, {"fill": "white"}, False),
        ({}, {"soft": 0.02}, {"outline": None}, False),
    ],
)
def test_only_a_fine_subject_edge_over_its_own_picture_is_cleaned(
    folder, monkeypatch, settings, shape_of_edge, extra, cleaned
):
    called = []
    spreading = compose.solid_colour_spread

    def recorded(*given):
        called.append(given)
        return spreading(*given)

    monkeypatch.setattr(compose, "solid_colour_spread", recorded)
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    song_and_lengths(folder)
    shape = (CUT_HIGH, CUT_WIDE)
    held = rounded(1 / FPS)
    save_fake_cutouts(folder, "c001", 0, held, Of.things, AT, shape, grown_cut_out)
    matte = {
        "matte": "subject",
        "settings": {"pieces": [{"at": list(AT), "lands": 0}], **settings},
        **shape_of_edge,
    }
    inset = {
        "clip": "c001",
        "in": 0,
        "freeze": True,
        "from": 0,
        "to": 0.5,
        "box": {"x": 0.5, "y": 0.5, "width": 0.8, "height": 0.8},
        "matte": matte,
        "outline": {},
        "shadow": {},
        **extra,
    }
    shot = {"clip": "c001", "in": 0, "freeze": True, "until": 1.2}
    plan = {"clips": [shot], "insets": [inset]}
    pmag("build", json.dumps(plan))
    pmag("render", "--draft")
    assert bool(called) == cleaned
