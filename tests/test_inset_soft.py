import json
import shutil

import numpy as np
import pytest
from helpers import fails, pmag
from test_insets import GREEN, box, draft_frames, shots, trip

from pocketmagpie.state import open_folder

__all__ = ["trip"]

FRAME_WIDTH, FRAME_HEIGHT = 180, 320
MIDDLE_ROW, MIDDLE_FRAME = 160, 12
BAR = box(0.5, 0.5, 0.5, 0.2)
SOFT = 0.0125
SLIDES = [{"at": 0.2, "value": 0.45}, {"at": 0.8, "value": 0.55}]
SIGMA_PIXELS = SOFT * FRAME_HEIGHT


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def inset(placed, **more):
    return {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": placed,
        "fill": "white",
    } | more


def rendered(*insets):
    pmag("build", json.dumps(shots(*insets)))
    return draft_frames().astype(float).mean(axis=-1)


def spread_of_edge(levels):
    steps = np.abs(np.diff(levels))
    where = np.arange(len(steps))
    centre = np.average(where, weights=steps)
    return np.sqrt(np.average((where - centre) ** 2, weights=steps))


def test_a_soft_inset_is_blurred_with_its_edge_on_all_sides(folder):
    frame = rendered(inset(BAR | {"soft": SOFT}))[MIDDLE_FRAME]
    across = frame[MIDDLE_ROW, 20:80]
    down = frame[100:155, FRAME_WIDTH // 2]
    for edge in (across, down):
        assert spread_of_edge(edge) == pytest.approx(SIGMA_PIXELS, rel=0.25)


def test_an_inset_comes_into_focus_by_keys(folder):
    focus = [{"at": 0.2, "value": 0.03}, {"at": 0.6, "value": 0, "ease": "linear"}]
    frames = rendered(inset(BAR | {"soft": focus}))
    early, later, sharp = (
        spread_of_edge(frames[number][MIDDLE_ROW, 10:80]) for number in (7, 13, 20)
    )
    assert early > later + 1 > sharp + 1


@pytest.mark.parametrize(
    ("placed", "corner"),
    [
        (box(0.5, 0.5, 1, 1), np.s_[:, :]),
        (box(0.25, 0.75, 0.5, 0.5), np.s_[-60:, :50]),
        (box(0.5, 0.5, 1, 0.5) | {"y": SLIDES}, np.s_[150:170, :]),
    ],
    ids=["whole frame", "lower left", "a band that slides"],
)
def test_a_soft_inset_does_not_fade_out_at_the_frame_edge(folder, placed, corner):
    frame = rendered(inset(placed | {"soft": SOFT}))[MIDDLE_FRAME]
    assert frame[corner].min() > 245


@pytest.mark.parametrize(
    ("more", "named"),
    [
        ({"window": True}, "window"),
        (
            {
                "matte": {"matte": "shape", "settings": {"shape": "circle"}},
                "matte_over": "frame",
            },
            "matte_over frame",
        ),
    ],
    ids=["window", "matte over frame"],
)
def test_soft_is_refused_where_the_edge_stays_put(folder, more, named):
    laid = inset(BAR | {"soft": SOFT}, **more)
    refused = fails("build", json.dumps(shots(laid)))
    assert f"soft in the box is not allowed with {named}" in refused


def test_an_inset_without_soft_is_printed_without_it(folder):
    pmag("build", json.dumps(shots(inset(BAR | {"soft": 0}))))
    assert "soft" not in pmag("build")["insets"][0]["box"]
