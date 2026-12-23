import json
import shutil

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import GRADIENT, box, draft_frames, trip

from pocketmagpie.assemble import load_revision
from pocketmagpie.state import open_folder

__all__ = ["trip"]

SHARP_LATE = [{"at": 0.6, "value": 0}, {"at": 0.9, "value": 0.05}]


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def two_shots(*, soft=None, then=None, **more):
    first = {"clip": GRADIENT, "in": 1, "until": 0.5}
    second = {"clip": GRADIENT, "in": 0.5, "until": 1.1}
    if soft is not None:
        second["soft"] = soft
    if then:
        first["then"] = then
    return {"clips": [first, second], **more}


def rendered(**given):
    pmag("build", json.dumps(two_shots(**given)))
    return draft_frames().astype(int)


def detail(picture):
    return np.abs(np.diff(picture[..., 0], axis=-1)).mean()


def test_an_inset_stays_sharp_over_a_soft_shot_with_no_dark_edges(folder):
    inset = {
        "clip": GRADIENT,
        "in": 0,
        "from": 0.5,
        "to": 1.1,
        "box": box(0.5, 0.5, 0.5, 0.3),
    }
    plain = rendered(insets=[inset])[20]
    soft = rendered(insets=[inset], soft=0.1)[20]
    inside = slice(120, 200), slice(50, 130)
    assert np.abs(soft[inside] - plain[inside]).max() <= 4
    assert detail(soft[:100]) < detail(plain[:100]) / 4
    for edge in (soft[0], soft[-1], soft[:, 0], soft[:, -1]):
        assert 90 < edge[..., 0].mean() < 170


def test_keyed_softness_is_in_reel_time_and_saved_in_the_shot(folder):
    plain = rendered()
    soft = rendered(soft=SHARP_LATE)
    assert np.abs(soft[:18] - plain[:18]).max() <= 4
    assert detail(soft[30]) < detail(plain[30]) / 3
    assert [key.at for key in load_revision(folder).clips[1].soft] == [0.1, 0.4]
    assert [key["at"] for key in pmag("build")["clips"][1]["soft"]] == [0.6, 0.9]
    assert "keyed soft" in fails("edit", "trim", 2, "--in", "+0.1s")


def test_a_transition_shows_a_soft_shot_soft(folder):
    mix = {"transition": "mix", "length": 0.4}
    plain = rendered(then=mix)
    soft = rendered(then=mix, soft=0.05)
    assert np.abs(soft[5] - plain[5]).max() <= 4
    assert detail(soft[20]) < detail(plain[20]) / 3


def test_keyed_softness_is_not_sharp_on_the_first_frame_of_a_part(folder):
    mix = {"transition": "mix", "length": 0.4}
    soft_early = [{"at": 0, "value": 0}, {"at": 0.2, "value": 0.05}]
    soft_late = [{"at": 0.5, "value": 0}, {"at": 0.6, "value": 0.05}]
    plain = rendered(then=mix)
    plan = two_shots(then=mix, soft=soft_late)
    plan["clips"][0]["soft"] = soft_early
    pmag("build", json.dumps(plan))
    soft = draft_frames().astype(int)
    for first_of_a_part in (9, 21):
        assert detail(soft[first_of_a_part]) < detail(plain[first_of_a_part]) / 2


def test_a_shot_without_softness_is_as_it_was(folder):
    pmag("build", json.dumps(two_shots()))
    before = load_revision(folder).fingerprinted()
    video = pmag("render", "--draft")["files"]
    pmag("build", json.dumps(two_shots(soft=0)))
    assert load_revision(folder).fingerprinted()["clips"] == before["clips"]
    assert "soft" not in before["clips"][1]
    assert "soft" not in pmag("build")["clips"][1]
    assert pmag("render", "--draft")["files"][0][-12:] == video[0][-12:]


def test_a_softness_key_outside_its_shot_is_refused(folder):
    plan = two_shots(soft=[{"at": 0.2, "value": 0.05}])
    refused = fails("build", json.dumps(plan))
    assert "soft key 1 (at 0.2) is outside the shot" in refused and "Fix:" in refused
