import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import make_trip, pmag, song_and_lengths

from pocketmagpie import effects, transitions
from pocketmagpie.assemble import Clip, Head, Revision, load_revision
from pocketmagpie.comments import add_comment
from pocketmagpie.project import ProjectSettings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library
from pocketmagpie.sheets import comment_view
from pocketmagpie.state import FolderSettings, frame_at, open_folder
from pocketmagpie.tools import run_tool

SMALL = {"long_edge": 256, "max_upscale": 3}
PRESETS = {
    "draft": {"long_edge": 256},
    "formats": {"reels_vertical": SMALL, "square": SMALL | {"fps": 25}},
}
CUT_ON_FRAME_7_5 = 0.3
CUT_ON_FRAME_22_5 = 0.9


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        make_trip(made, 192)
        FolderSettings(presets=PRESETS).save(open_folder(made).state / "folder.json")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(open_folder(made))

    return shared_template("half_frames", build)


@pytest.fixture
def folder(tmp_path, trip, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    song_and_lengths(folder)
    return folder


THREE_SHOTS = [("a.mp4", 1, 1.3), ("b.mov", 0.5, 1.1), ("a.mp4", 0.3, 0.6)]


def cut_with_shots_on_half_frames(folder, then, uses, places=THREE_SHOTS):
    files = {file.path: file.id for file in library(folder).files}
    clips = [
        Clip(slot=n, shot=f"s{n}", file=files[path], **{"in": a}, out=b, why="")
        for n, (path, a, b) in enumerate(places, 1)
    ]
    for clip in clips[:2]:
        clip.then = then
    head = Head(alternative="a", revision=1)
    edits = folder.state / "project/edits"
    Revision(
        **head.model_dump(),
        parent=None,
        command="assemble",
        settings=ProjectSettings.model_validate(
            {"formats": ["square", "reels_vertical"], "look": {"preset": None}}
        ),
        clips=clips,
        effects=uses,
    ).save(edits / "a/r0001.json")
    head.save(edits / "head.json")


def square_frames():
    videos = map(Path, pmag("render", "--draft")["files"])
    [video] = [each for each in videos if "-square-" in each.name]
    raw = run_tool("ffmpeg", "-i", video, "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, 256, 256, 3)[:, 128, 128]


@pytest.mark.parametrize(
    "then",
    [
        transitions.Then(),
        transitions.Then(
            transition="mix", length=0.16, settings=transitions.check("mix", {})
        ),
    ],
    ids=["cuts", "across a transition"],
)
def test_an_effect_from_cut_to_cut_on_half_frames_covers_the_shots_frames(folder, then):
    red = effects.Use.model_validate(
        {
            "effect": "flat",
            "from": CUT_ON_FRAME_7_5,
            "to": CUT_ON_FRAME_22_5,
            "settings": {"colour": "#ff0000"},
        }
    )
    cut_with_shots_on_half_frames(folder, then, [])
    plain = square_frames()
    cut_with_shots_on_half_frames(folder, then, [red])
    covered = square_frames()

    is_red = [bool(r > 180 and g < 70) for r, g, _ in covered]
    assert [n for n, red_here in enumerate(is_red) if red_here] == list(range(7, 22))
    first_changed = next(
        n for n, step in enumerate(np.diff(plain[:, 0].astype(int)), 1) if step > 8
    )
    assert first_changed == (7 if then.transition == "cut" else 6)
    if then.transition == "cut":
        second_shot = [n for n, level in enumerate(plain[:, 0]) if level > 90]
        assert second_shot == list(range(7, 22))


def test_a_cut_and_an_effect_at_a_half_frame_are_built_on_the_same_frame(folder):
    half_frame = 0.25
    plan = {
        "clips": [
            {"clip": "c001", "in": 1, "until": half_frame},
            {"clip": "c002", "in": 0.5, "until": 1.25},
        ],
        "effects": [{"effect": "flat", "from": half_frame, "settings": {}}],
    }

    pmag("build", json.dumps(plan))

    built = load_revision(folder)
    assert built.clips[0].length == pytest.approx(7 / 30, abs=1e-6)
    assert built.effects[0].from_ == pytest.approx(7 / 30, abs=1e-6)


def test_a_comment_at_the_end_of_a_reel_that_ends_on_a_half_frame_has_a_still(folder):
    cut_with_shots_on_half_frames(folder, transitions.Then(), [], THREE_SHOTS[:1])
    pmag("render", "--draft")

    made = add_comment(folder, "the end", 0.299, spot=(0.5, 0.5, "square"))

    assert made.start == pytest.approx(6 / 25)
    assert comment_view(folder, made)["still"]


@pytest.mark.parametrize("effect_start", [16.633333, 16.633334])
def test_times_a_thousandth_past_a_half_frame_land_on_one_frame(effect_start):
    assert frame_at(effect_start, 29.97) == 498


def test_shot_lengths_that_add_up_past_a_half_frame_still_land_on_it():
    stored_sum = 0.100001 + 0.2
    assert frame_at(stored_sum, 25) == 7
