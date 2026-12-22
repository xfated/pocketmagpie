import json

import cv2
import numpy as np
import pytest
from helpers import build_two_shots, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import signoff
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.presets import presets
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render, render_inputs
from pocketmagpie.state import FolderSettings, config, fingerprint, open_folder
from pocketmagpie.tools import run_tool

SMALL = {
    "draft": {"long_edge": 320},
    "formats": {"reels_vertical": {"long_edge": 320, "max_upscale": 2}},
}
WIDTH, HEIGHT = 180, 320
FPS = 30
CARD_SECONDS = 1.5


@pytest.fixture(scope="module")
def renders(shared_template):
    def build(made):
        make_trip(made, 192)
        folder = open_folder(made)
        FolderSettings(presets=SMALL).save(folder.state / "folder.json")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            build_two_shots(folder, patch)
            _keep(folder, "plain")
            pmag("signoff", "--end-card", "--seconds", CARD_SECONDS)
            _keep(folder, "card")
            pmag("signoff", "--corner-mark", "--corner", "left")
            _keep(folder, "both")

    return shared_template("signoff", build)


def _keep(folder, name):
    [made] = render(folder, final=False).files
    (folder.root / f"{name}.path").write_text(made)


def _video(folder, name):
    return (folder / f"{name}.path").read_text()


def _frames(path):
    raw = run_tool(
        "ffmpeg", "-i", path, "-an", "-f", "rawvideo", "-pix_fmt", "gray", timeout=60
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH).astype(np.int16)


def _sound(path):
    raw = run_tool(
        "ffmpeg", "-i", path, "-vn", "-ac", "1", "-ar", "8000", "-f", "f32le"
    )
    return np.frombuffer(raw, np.float32)


def test_it_is_off_and_adds_nothing(renders):
    folder = open_folder(renders)
    pmag("signoff", "--no-end-card", "--no-corner-mark")
    inputs = render_inputs(folder, load_revision(folder))
    without = presets(folder).model_dump(exclude={"proxy", "signoff"})
    assert "signoff" not in inputs
    assert inputs["presets"] == fingerprint(without)


def test_the_end_card_follows_an_unchanged_edit(renders):
    plain, card = (_frames(_video(renders, name)) for name in ["plain", "card"])
    added = round(CARD_SECONDS * FPS)
    assert len(card) == len(plain) + added
    assert np.array_equal(card[: len(plain)], plain)
    assert np.abs(card[len(plain)] - plain[-1]).mean() < 4
    middle = card[len(plain) + added * 2 // 3]
    centre = middle[HEIGHT // 2 - 30 : HEIGHT // 2 + 30, 30:-30]
    assert centre.max() > 180
    assert middle[: HEIGHT // 4].max() < 110
    assert card[-1].max() < 30


def test_the_sound_is_the_same_and_then_silent(renders):
    plain, card = (_sound(_video(renders, name)) for name in ["plain", "card"])
    compared = len(plain) - 800
    assert np.abs(card[:compared] - plain[:compared]).max() < 0.02
    assert len(card) - len(plain) == pytest.approx(CARD_SECONDS * 8000, abs=1000)
    assert np.abs(card[len(plain) + 800 :]).max() < 0.001


def test_the_corner_mark_is_in_its_corner_over_the_reel_only(renders):
    card, both = (_frames(_video(renders, name)) for name in ["card", "both"])
    edit = len(card) - round(CARD_SECONDS * FPS)
    changed = np.abs(both[edit // 2] - card[edit // 2])
    top = int(0.14 * HEIGHT) - 4
    corner = changed[top : top + 30, : WIDTH // 2]
    assert corner.max() > 60
    rest = changed.copy()
    rest[top : top + 30, : WIDTH // 2] = 0
    assert np.percentile(rest, 99.5) < 8
    assert np.abs(both[0] - card[0]).max() < 20
    mid_card = edit + round(CARD_SECONDS * FPS) // 2
    assert np.percentile(np.abs(both[mid_card] - card[mid_card]), 99.9) < 8


def test_the_mark_is_drawn_with_its_holes(tmp_path):
    drawn = cv2.imread(str(signoff.mark("corner", 800, tmp_path)), cv2.IMREAD_UNCHANGED)
    solid = (drawn[..., 3] > 250) & (drawn[..., 0] > 250)
    count, _, _, _ = cv2.connectedComponentsWithStats((~solid).astype(np.uint8))
    assert drawn[..., 3][0, 0] == 0
    assert count > 3


def _signoff(*args):
    result = CliRunner().invoke(app, ["signoff", *args, "--json"])
    assert result.exit_code == 0, result.stderr
    return json.loads(result.stdout)


def test_the_command_sets_this_video_or_every_video(tmp_path):
    open_folder(tmp_path)
    assert _signoff()["signoff"] == {
        "end_card": False,
        "corner_mark": False,
        "seconds": 2.0,
        "corner": "right",
    }
    assert _signoff("--end-card", "--every-video", "--dry-run")["signoff"]["end_card"]
    assert config().presets == {}
    _signoff("--end-card", "--every-video")
    assert config().presets == {"signoff": {"end_card": True}}
    assert _signoff()["signoff"]["end_card"]
    assert not _signoff("--no-end-card")["signoff"]["end_card"]
    answer = _signoff("--end-card", "--every-video")
    assert not answer["signoff"]["end_card"]
    assert answer["folder_overrides"] == ["end_card"]


def test_a_wrong_value_is_refused_and_saves_nothing(tmp_path):
    open_folder(tmp_path)
    for every in [[], ["--every-video"]]:
        result = CliRunner().invoke(app, ["signoff", "--seconds", "9", *every])
        assert result.exit_code == 1
        assert "signoff.seconds" in result.stderr
    assert config().presets == {}
