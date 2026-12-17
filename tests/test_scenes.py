import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import scenes, sheets
from pocketmagpie.analyse import Features, Scores
from pocketmagpie.cli import app
from pocketmagpie.colour import Tone
from pocketmagpie.scan import scan
from pocketmagpie.scenes import Scene, SceneSettings, colour_changes, tone_changes
from pocketmagpie.sheets import SHEET_PIXELS
from pocketmagpie.state import open_folder

FIXTURES = Path(__file__).parent / "synthetic"
CHANGES = [0, 0.1, 0.9, 0.1, 0, 0.8, 0.7, 0]


def bounds(changes, length, threshold, min_seconds):
    settings = SceneSettings(threshold=threshold, min_seconds=min_seconds)
    return [(s.start, s.end) for s in scenes.scene_bounds(changes, length, settings)]


def test_a_scene_starts_where_the_change_passes_the_threshold_and_lasts_min_seconds():
    assert bounds(CHANGES, 7.4, 0.5, 2) == [(0, 2), (2, 5), (5, 7.4)]
    [whole] = scenes.scene_bounds(
        CHANGES, 7.4, SceneSettings(threshold=0.95, min_seconds=2)
    )
    assert whole == Scene(start=0, end=7.4, still=3.7)
    assert bounds([0, 0, 0.6, 0.9, 0, 0, 0, 0, 0], 9, 0.5, 2) == [(0, 3), (3, 9)]
    assert bounds([0, 0, 0, 0.9, 0, 0, 0.9, 0], 8, 0.5, 3) == [(0, 3), (3, 8)]
    assert bounds([0, 0.9, 0, 0, 0, 0, 0, 0.9], 8, 0.5, 2) == [(0, 8)]


def test_a_pan_inside_one_scene_changes_less_than_a_new_scene():
    wall = np.random.default_rng(1).integers(0, 255, (180, 640), np.uint8)
    wall = cv2.resize(wall, (1280, 360), interpolation=cv2.INTER_NEAREST)

    def picture(shift, tint):
        grey = wall[:180, shift : shift + 320]
        return (np.stack([grey] * 3, -1) * tint).astype(np.uint8)

    warm, cool = (1, 0.6, 0.2), (0.2, 0.6, 1)
    panned = [picture(40 * n, warm) for n in range(6)]
    cut = panned + [picture(40 * n, cool) for n in range(6)]
    default = SceneSettings().threshold
    assert max(colour_changes(panned)) < default
    changes = colour_changes(cut)
    assert changes.index(max(changes)) == 6
    assert changes[6] > default


def test_a_new_look_changes_the_tones_more_than_the_same_look():
    def seconds(*lights):
        return Features(
            seconds=[Scores(steadiness=1, sharpness=1, exposure=1, motion=0)]
            * len(lights),
            length=len(lights),
            subjects=[],
            tones=[Tone(light=v, black=0, white=0) for v in lights],
        )

    assert tone_changes(seconds(0.2, 0.2, 0.7, 0.7)) == pytest.approx([0, 0, 0.5, 0])


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    shutil.copy(FIXTURES / "two_scenes.mp4", folder.root)
    scan(folder)
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


@pytest.mark.parametrize("method", ["colour_window", "tones"])
def test_a_clip_with_two_scenes_lists_both_with_a_numbered_still_each(
    folder, monkeypatch, method
):
    assert "Fix: pmag proxies" in pmag("scenes", "c001").stderr
    pmag("proxies")
    settings = ["scenes.min_seconds=2", "scenes.threshold=0.1"]
    assert pmag("set-folder", f"scenes.method={method}", *settings).exit_code == 0
    result = pmag("scenes", "c001", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    [first, second] = found["scenes"]
    assert first["start"] == 0
    assert first["end"] == second["start"] == pytest.approx(3, abs=1)
    assert second["end"] == found["length"] == pytest.approx(6, abs=0.1)
    assert [first["scene"], second["scene"]] == [1, 2]
    for scene in (first, second):
        assert scene["start"] < scene["still"] < scene["end"]
    sheet = cv2.imread(found["file"])
    assert sheet.shape[1] == SHEET_PIXELS

    monkeypatch.setattr(
        scenes, "pictures_per_second", lambda *_: pytest.fail("decoded again")
    )
    assert json.loads(pmag("scenes", "c001", "--json").stdout) == found

    assert pmag("set-folder", "scenes.threshold=5").exit_code == 0
    assert len(json.loads(pmag("scenes", "c001", "--json").stdout)["scenes"]) == 1
    assert "isn't a clip" in pmag("scenes", "c099").stderr


def test_every_scene_is_listed_but_the_sheet_stops_at_the_most_stills(
    folder, monkeypatch
):
    pmag("proxies")
    many = [Scene(start=n, end=n + 1, still=n + 0.5) for n in range(60)]
    monkeypatch.setattr(sheets, "clip_scenes", lambda *_: many)
    monkeypatch.setattr(
        sheets,
        "_thumbnail",
        lambda _v, _t, box: np.zeros((box[1], box[0], 3), np.uint8),
    )
    found = json.loads(pmag("scenes", "c001", "--json").stdout)
    assert [scene["scene"] for scene in found["scenes"]] == list(range(1, 61))
    assert found["stills"] == sheets.MAX_STILLS
    assert found["length"] == 60
    plain = pmag("scenes", "c001").stdout
    assert "60  59-60 s" in plain
    assert "stops at scene 48" in plain
    assert "Fix: raise scenes.min_seconds or scenes.threshold" in plain
    assert "pmag frames" in plain
