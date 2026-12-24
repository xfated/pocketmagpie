import json
import shutil

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import GREEN, box, draft_frames, shots, trip

from pocketmagpie.state import open_folder

__all__ = ["trip"]

SHADOW = {"size": 0.03, "opacity": 1, "y": 0.05}
ROUND = {"matte": "gate", "settings": {"round": 0.3}}
BOX = box(0.5, 0.5, 0.5, 0.3)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def inset(**more):
    return {"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": BOX} | more


def built(**more):
    return pmag("build", json.dumps(shots(inset(**more))))


def rendered(**more):
    built(**more)
    return draft_frames().astype(int)


def test_the_printed_edit_has_a_shadow_only_when_one_is_given(folder):
    built()
    assert "shadow" not in pmag("build")["insets"][0]
    built(shadow={})
    assert pmag("build")["insets"][0]["shadow"] == {}


@pytest.mark.parametrize(
    "changes", [{"window": True}, {"blend": "screen"}], ids=["window", "blend"]
)
def test_a_shadow_is_refused_where_it_cannot_follow_the_picture(folder, changes):
    plan = shots(inset(shadow={}, **changes))
    assert "shadow is not allowed with" in fails("build", json.dumps(plan))


def test_the_shadow_falls_below_on_both_sides_of_a_cut_and_leaves_the_inset(folder):
    plain = rendered(matte=ROUND)
    shaded = rendered(matte=ROUND, shadow=SHADOW)
    below, above, inside, corner = (214, 90), (104, 90), (160, 90), (113, 46)
    for number, underlay in ((10, 0), (20, 2)):
        frame, bare = shaded[number], plain[number]
        assert frame[below][underlay] < bare[below][underlay] - 80
        assert np.abs(frame[above] - bare[above]).max() <= 4
        assert np.abs(frame[inside] - bare[inside]).max() <= 4
        assert frame[corner][underlay] > 40
    assert np.abs(shaded[2] - plain[2]).max() <= 4


def test_a_window_cut_out_by_a_matte_casts_a_shadow_too(folder):
    plain = rendered(matte=ROUND, window=True)
    shaded = rendered(matte=ROUND, window=True, shadow=SHADOW)
    below = (214, 90)
    assert shaded[10][below][0] < plain[10][below][0] - 80


def test_the_shadow_moves_scales_and_fades_with_the_inset_past_the_frame(folder):
    keyed = BOX | {
        "x": [{"at": 0.2, "value": 0.5}, {"at": 0.7, "value": 0.7}],
        "scale": [{"at": 0.2, "value": 1}, {"at": 0.7, "value": 2.2}],
        "opacity": [{"at": 0.2, "value": 0}, {"at": 0.4, "value": 1}],
    }
    plain = rendered(box=keyed)
    shaded = rendered(box=keyed, shadow=SHADOW | {"colour": "white", "y": 0.1})
    assert np.abs(shaded[6] - plain[6]).max() <= 4
    for number, bottom, column in ((12, 0.722, 101), (22, 0.83, 120)):
        row = int(bottom * 320) + 6
        assert shaded[number, row, column][1] > plain[number, row, column][1] + 40


def green_width(frame):
    red, green, blue = frame[160].T
    return int(((green > 60) & (red < 60) & (blue < 60)).sum())


def test_an_inset_keeps_its_keyed_size_while_its_opacity_is_keyed(folder):
    grown = BOX | {
        "scale": [{"at": 0.2, "value": 1}, {"at": 0.5, "value": 2}],
        "opacity": [{"at": 0.2, "value": 1}, {"at": 0.7, "value": 1}],
    }
    frames = rendered(box=grown)
    assert [green_width(frames[n]) for n in (6, 20)] == pytest.approx([90, 180], abs=2)


def test_the_shadow_follows_a_matte_that_changes(folder):
    wipe = {"matte": "wipe"}
    plain = rendered(matte=wipe)
    shaded = rendered(matte=wipe, shadow=SHADOW)
    below_left, below_right = (214, 60), (214, 125)
    assert shaded[13][below_left][0] < plain[13][below_left][0] - 80
    assert shaded[13][below_right][0] > plain[13][below_right][0] - 10
    assert shaded[22][below_right][2] < plain[22][below_right][2] - 60
