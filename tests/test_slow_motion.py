import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import disc_clip, fails, pmag, song_and_lengths

from pocketmagpie import timing
from pocketmagpie.assemble import load_revision
from pocketmagpie.render import reel_frames
from pocketmagpie.state import FolderSettings, open_folder

CLIP_FPS, REEL_FPS, DISC_PIXELS_A_PICTURE = 10, 30, 20
DISC_EDGE_AT_START = 150 + 70


@pytest.fixture(scope="module")
def template(shared_template):
    def build(made):
        FolderSettings(presets={"draft": {"long_edge": 640}}).save(
            open_folder(made).state / "folder.json"
        )
        disc_clip(made)
        song_and_lengths(open_folder(made))
        pmag("set", "look.preset=null")

    return shared_template("slow_motion", build)


@pytest.fixture
def folder(tmp_path, template, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    return open_folder(shutil.copytree(template, tmp_path / "Trip"))


def shot(until=1, **more):
    return {"clip": "c001", "in": 0.3, "until": until, **more}


def disc_edges(video):
    reader, edges = cv2.VideoCapture(str(video)), []
    while (read := reader.read())[0]:
        red = read[1][read[1].shape[0] // 2, :, 2].astype(int)
        edges.append(int(np.flatnonzero(red > 150)[-1]))
    return np.array(edges)


def drafted(*clips):
    pmag("build", json.dumps({"clips": list(clips)}))
    made = pmag("render", "--draft")
    return Path(made["files"][0]), made["warnings"]


def moves_evenly(edges, expected_step):
    steps = np.diff(edges)
    # The disc's edge is blurred a little by the coding, by a pixel at most.
    assert np.abs(steps - expected_step).max() <= 3
    assert edges[-1] - edges[0] == pytest.approx(expected_step * len(steps), abs=3)


def test_a_slow_shot_moves_in_every_frame_and_says_its_pictures_are_made(folder):
    video, warnings = drafted(shot(speed=0.5))
    edges = disc_edges(video)
    assert len(edges) == REEL_FPS
    wide = cv2.VideoCapture(str(video)).get(cv2.CAP_PROP_FRAME_HEIGHT) / 360
    step = DISC_PIXELS_A_PICTURE * CLIP_FPS / REEL_FPS * 0.5 * wide
    moves_evenly(edges, step)
    assert "pmag makes the pictures in between" in " ".join(warnings)


def test_a_still_of_a_slow_shot_shows_what_the_video_shows(folder):
    video, _ = drafted(shot(speed=0.5))
    edges = disc_edges(video)
    cut = load_revision(folder)
    stills = reel_frames(folder, cut, "reels_vertical", [7, 20])
    for frame, still in stills.items():
        assert disc_edges(still.video)[still.frame] == pytest.approx(
            edges[frame], abs=2
        )


def test_a_steadied_slow_shot_still_moves_in_every_frame(folder):
    steady = {"smoothing": 0.1, "edges": "black"}
    video, _ = drafted(shot(speed=0.5, steady=steady))
    assert (np.diff(disc_edges(video)) != 0).mean() > 0.8


def test_backwards_is_only_as_slow_as_the_clip_allows(folder):
    plan = json.dumps({"clips": [shot(speed=0.5, reverse=True)]})
    assert "slowest speed of c001 is 1" in fails("build", plan)


@pytest.mark.parametrize(
    ("first", "frames"), [(-3, 0), (0, 0), (4, 4), (60, 9)], ids=str
)
def test_the_run_up_of_made_pictures_stays_inside_the_shot(first, frames):
    slow = timing.Playback(0.5, making_run_up=9)
    assert timing.run_up(slow, first) == frames
    assert timing.run_up(timing.Playback(0.5), first) == 0
