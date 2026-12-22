import json
import shutil
import subprocess

import numpy as np
import pytest
from helpers import pmag
from test_insets import BLUE, GREEN, box, draft_frames, shots, trip

from pocketmagpie.assemble import load_revision
from pocketmagpie.compose import layered
from pocketmagpie.effects.base import BLEND_MODES
from pocketmagpie.state import open_folder
from pocketmagpie.tools import find_tool

__all__ = ["trip"]

SIZE = 64
UNDER = np.array([64, 128, 192])
OVER = np.array([192, 128, 64])


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def hexed(rgb):
    return "0x" + "".join(f"{level:02x}" for level in rgb)


def layered_frames(mode, opacity=1.0, shown="1"):
    overlay = f"overlay=x={SIZE // 2}:y=0:format=gbrp:eof_action=pass:enable='{shown}'"
    sources = (
        f"color=c={hexed(UNDER)}:s={SIZE}x{SIZE}:r=30:d=0.1,format=gbrp[base];"
        f"color=c={hexed(OVER)}:s={SIZE // 2}x{SIZE}:r=30:d=0.1,format=gbrap,"
        f"colorchannelmixer=aa={opacity}[inset0]"
    )
    graph = layered("base", 0, overlay, mode, f"enable='{shown}'", "out")
    command = [find_tool("ffmpeg"), "-v", "error", "-filter_complex"]
    command += [f"{sources};{graph}", "-map", "[out]", "-pix_fmt", "rgb24"]
    command += ["-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, SIZE, SIZE, 3).astype(int)


def joined(mode):
    a, b = UNDER / 255, OVER / 255
    return (
        255
        * {
            "add": np.minimum(1, a + b),
            "screen": 1 - (1 - a) * (1 - b),
            "multiply": a * b,
            "overlay": np.where(a < 0.5, 2 * a * b, 1 - 2 * (1 - a) * (1 - b)),
            "soft-light": np.where(
                b < 0.5, a - (1 - 2 * b) * a * (1 - a), a + (2 * b - 1) * (a**0.5 - a)
            ),
            "lighten": np.maximum(a, b),
            "darken": np.minimum(a, b),
            "difference": np.abs(a - b),
        }[mode]
    )


@pytest.mark.parametrize("mode", [mode for mode in BLEND_MODES if mode != "soft-light"])
def test_the_inset_joins_by_its_mode_inside_its_box_only(mode):
    frame = layered_frames(mode)[0]
    assert (frame[:, : SIZE // 2] == UNDER).all()
    assert np.abs(frame[:, SIZE // 2 :] - joined(mode)).max() <= 2


def test_soft_light_leaves_the_outside_of_the_box_and_changes_the_inside():
    frame = layered_frames("soft-light")[0]
    assert (frame[:, : SIZE // 2] == UNDER).all()
    assert np.abs(frame[:, SIZE // 2 :] - UNDER).max() > 10


@pytest.mark.parametrize("mode", ["screen", "multiply"])
def test_a_half_clear_inset_joins_half_as_much(mode):
    frame = layered_frames(mode, opacity=0.5)[0]
    expected = (UNDER + joined(mode)) / 2
    assert np.abs(frame[0, -1] - expected).max() <= 2


@pytest.mark.parametrize("mode", ["difference", "overlay"])
def test_outside_its_time_the_picture_is_untouched(mode):
    assert (layered_frames(mode, shown="0") == UNDER).all()


def pixel(frames, number, x, y):
    height, width = frames.shape[1:3]
    return frames[number, int(y * height), int(x * width)].astype(int)


def is_colour(found, red, green, blue):
    return np.abs(found - [red, green, blue]).max() < 40


def over_red(folder, *insets, **more):
    pmag("build", json.dumps(shots(*insets, **more)))
    return draft_frames()


def green(**more):
    return {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
        "blend": "screen",
        **more,
    }


def test_a_screened_inset_lights_the_shots_over_a_cut(folder):
    frames = over_red(folder, green())
    assert is_colour(pixel(frames, 12, 0.5, 0.5), 255, 128, 0)
    assert is_colour(pixel(frames, 20, 0.5, 0.5), 0, 128, 255)
    assert is_colour(pixel(frames, 12, 0.1, 0.1), 255, 0, 0)
    assert is_colour(pixel(frames, 2, 0.5, 0.5), 255, 0, 0)


def test_a_screened_inset_stays_screened_through_a_transition_window(folder):
    then = {"transition": "mix", "length": 0.4}
    frames = over_red(folder, green(), then=then)
    middle = pixel(frames, 15, 0.5, 0.5)
    assert middle[0] > 80 and middle[1] > 90 and middle[2] > 80


def test_a_matte_and_keyed_opacity_apply_before_the_blend(folder):
    keyed = [{"at": 0.2, "value": 0}, {"at": 0.4, "value": 1}]
    half = green(
        box=box(0.5, 0.5, 1, 1, opacity=keyed),
        matte={"matte": "wipe", "settings": {"from": 0.5, "to": 0.51}},
    )
    frames = over_red(folder, half)
    assert is_colour(pixel(frames, 6, 0.2, 0.5), 255, 0, 0)
    assert is_colour(pixel(frames, 13, 0.2, 0.5), 255, 128, 0)
    assert is_colour(pixel(frames, 13, 0.8, 0.5), 255, 0, 0)


def test_normal_insets_over_and_under_stay_normal(folder):
    under = {
        "clip": BLUE,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 1, 0.5),
    }
    over = dict(under, box=box(0.8, 0.5, 0.2, 0.2))
    frames = over_red(folder, under, green(box=box(0.5, 0.5, 1, 1)), over)
    assert is_colour(pixel(frames, 12, 0.3, 0.5), 0, 128, 255)
    assert is_colour(pixel(frames, 12, 0.3, 0.1), 255, 128, 0)
    assert is_colour(pixel(frames, 12, 0.8, 0.5), 0, 0, 255)


def test_blend_is_saved_and_printed_only_when_not_normal(folder):
    pmag("build", json.dumps(shots(green())))
    assert load_revision(folder).insets[0].blend == "screen"
    assert pmag("build")["insets"][0]["blend"] == "screen"
    pmag("build", json.dumps(shots(green(blend="normal"))))
    assert "blend" not in pmag("build")["insets"][0]
    assert "blend" not in load_revision(folder).fingerprinted()["insets"][0]


def test_a_normal_inset_renders_as_one_without_the_setting(folder):
    without = green()
    del without["blend"]
    pmag("build", json.dumps(shots(without)))
    first = pmag("render", "--draft")["files"]
    pmag("build", json.dumps(shots(green(blend="normal"))))
    assert pmag("render", "--draft")["files"] == first


def test_an_unknown_blend_is_refused(folder):
    with pytest.raises(AssertionError, match="blend"):
        pmag("build", json.dumps(shots(green(blend="burn"))))
