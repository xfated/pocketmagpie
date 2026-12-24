import json

import pytest
from helpers import pmag
from test_insets import BLUE, FPS, GREEN, RED, draft_frames, folder, trip

__all__ = ["folder", "trip"]

PUSH = {"transition": "push", "length": 0.4, "settings": {"blur": 0, "ease": "linear"}}
CUT = {"transition": "cut"}
WHITE = {"effect": "flat", "from": 0, "to": 2, "settings": {"colour": "white"}}
MIDDLE = {"x": 0.5, "y": 0.5, "width": 0.4, "height": 0.4}
CORNER = {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2}


def under(effect, **more):
    return effect | more | {"settings": effect["settings"] | {"under_insets": True}}


def inset(**more):
    whole = {"clip": GREEN, "in": 0.5, "from": 0, "to": 2, "box": MIDDLE}
    return whole | more


def drawn(effects, *insets, then=CUT):
    edit = {
        "clips": [
            {"clip": RED, "in": 1, "until": 1, "then": then},
            {"clip": BLUE, "in": 1, "until": 2},
        ],
        "insets": list(insets),
        "effects": effects,
    }
    pmag("build", json.dumps(edit))
    return draft_frames().astype(int)


def colour(frame, x, y):
    height, width, _ = frame.shape
    red, green, blue = frame[int(y * height), int(x * width)]
    if min(red, green, blue) > 200:
        return "white"
    return max((red, "red"), (green, "green"), (blue, "blue"))[1]


@pytest.mark.parametrize("then", [CUT, PUSH], ids=["cut", "push"])
@pytest.mark.parametrize("second", [0.4, 0.95, 1.1, 1.6])
def test_an_effect_under_the_insets_hides_the_shot_and_not_the_inset(
    folder, then, second
):
    frame = drawn([under(WHITE)], inset(shadow={}), then=then)[round(second * FPS)]

    assert colour(frame, 0.5, 0.5) == "green"
    assert colour(frame, 0.1, 0.9) == "white"


def test_an_effect_lies_over_the_insets_unless_it_is_put_under(folder):
    frame = drawn([WHITE], inset())[5]

    assert colour(frame, 0.5, 0.5) == "white"


@pytest.mark.parametrize("then", [CUT, PUSH], ids=["cut", "push"])
def test_an_inset_that_is_part_of_its_shot_lies_under_the_effect(folder, then):
    part = inset(box=CORNER, in_shot=True, to=1)
    frame = drawn([under(WHITE)], part, inset(), then=then)[round(0.9 * FPS)]

    assert colour(frame, 0.1, 0.1) == "white"
    assert colour(frame, 0.5, 0.5) == "green"


def test_effects_under_the_insets_are_drawn_before_the_rest_also_without_an_inset(
    folder,
):
    black = WHITE | {"settings": {"colour": "black"}}
    frames = drawn([black, under(WHITE)], inset(**{"from": 1, "to": 2}))

    assert frames[5].max() < 20
    assert frames[round(1.5 * FPS)].max() < 20


def test_left_at_its_default_it_is_not_saved(folder):
    left_out = WHITE | {"settings": {"colour": "white", "under_insets": False}}
    drawn([left_out], inset())

    assert "under_insets" not in json.dumps(pmag("build"))
