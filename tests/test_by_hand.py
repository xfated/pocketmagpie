import json

import pytest
import test_transitions
from helpers import build_two_shots, pmag

from pocketmagpie import by_hand
from pocketmagpie.by_hand import changeable

trip = test_transitions.trip
folder = test_transitions.folder


@pytest.fixture
def three_shots(folder, monkeypatch):
    build_two_shots(folder, monkeypatch)
    return folder


def shot(clip="c001", **more):
    return {"clip": clip, "in": 1.5} | more


def build(middle, first=None, last=None, **parts):
    shots = [first or shot(**{"in": 0}), middle, last or shot("c002", **{"in": 0.5})]
    placed = [each | {"until": n * 0.5} for n, each in enumerate(shots, 1)]
    return pmag("build", json.dumps({"clips": placed} | parts))


def zoom(*values):
    keys = [{"at": 0.5 + n * 0.2, "value": value} for n, value in enumerate(values)]
    return {"move": "frame", "settings": {"zoom": keys}}


def reasons(folder):
    return {each.part: each.reason for each in changeable(folder).shots if each.reason}


SMOOTHED = {"smoothing": 1, "edges": "zoom"}
SLIDE = {"transition": "slide", "length": 0.2}
FROM_ONE_TO_THREE = [
    (shot(), {}),
    (
        shot(moves=[zoom(1, 1.3)], speed=0.5, steady=SMOOTHED, soft=0.01),
        {},
    ),
    (shot(then=SLIDE), {"clips/2": by_hand.FLOWS, "clips/3": by_hand.FLOWS}),
]


@pytest.mark.parametrize(("middle", "expected"), FROM_ONE_TO_THREE)
def test_which_shots_can_be_swapped(three_shots, middle, expected):
    build(middle)

    assert reasons(three_shots) == expected
