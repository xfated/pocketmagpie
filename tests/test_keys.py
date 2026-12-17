import pytest
from contracts.checks import decode_gray
from pydantic import ValidationError

from pocketmagpie import effects
from pocketmagpie.keys import Keyed, expression
from pocketmagpie.song import Beats

FPS = 30
UNIT = Keyed(0, 1)


def put(*keys, name="opacity"):
    return {"picture": "logo", name: list(keys)}


def refused(settings, **kwargs):
    with pytest.raises((ValidationError, ValueError)) as caught:
        effects.check("overlay", settings, **kwargs)
    return str(caught.value)


def values(keys, frames=31):
    return [
        round(v / 255, 2)
        for v in decode_gray(
            f"255*({expression(keys, FPS, UNIT, variable='T')})", frames
        )
    ]


def test_wrong_keys_are_refused_with_the_key_named(library):
    assert "key 2 (at 1): out of order" in refused(
        put({"at": 2, "value": 0}, {"at": 1, "value": 1})
    )
    assert "key 2 (at 1): at the same time as key 1" in refused(
        put({"at": 1, "value": 0}, {"at": 1, "value": 1})
    )
    assert "key 1 (at 1): value 2 is outside 0 to 1" in refused(
        put({"at": 1, "value": 2})
    )
    assert "ease" in refused(put({"at": 1, "value": 1, "ease": "bounce"}))
    assert "x1 and x2" in refused(put({"at": 1, "value": 1, "ease": [2, 0, 1, 1]}))
    assert "must be from 0 to 1" in refused({"picture": "logo", "x": 3})


def test_keys_outside_the_effects_time_are_refused_with_the_key_named(library):
    settings = put({"at": 1, "value": 0}, {"at": 5, "value": 1})
    assert "opacity: key 2 (at 5) is outside the effect's time, 1 to 4" in refused(
        settings, within=(1, 4)
    )
    assert effects.check("overlay", settings, within=(1, 5))["opacity"][1]["at"] == 5


def test_a_key_may_be_a_beat(library):
    beats = Beats([0, 0.5, 1.0], FPS)
    saved = effects.check("overlay", put({"at": "1b", "value": 0.5}), beats=beats)
    assert saved["opacity"] == [{"at": 0.5, "value": 0.5, "ease": "linear"}]


def test_a_number_still_gives_the_same_settings(library):
    saved = effects.check("overlay", {"picture": "logo", "opacity": 0.5})
    assert saved["opacity"] == 0.5


def test_each_ease_moves_into_its_key_and_is_exact_on_the_frame_of_the_key():
    start, end = 10, 20

    def moved(ease):
        return values(
            [
                {"at": start / FPS, "value": 0.2},
                {"at": end / FPS, "value": 0.8, "ease": ease},
            ]
        )

    for ease in ["linear", "hold", "cubic-in", "cubic-out", "cubic-in-out"]:
        found = moved(ease)
        assert found[: start + 1] == [0.2] * (start + 1)
        assert found[end:] == [0.8] * (31 - end)
    assert moved("linear")[15] == 0.5
    assert moved("hold")[19] == 0.2
    assert moved("cubic-in")[15] < 0.3
    assert moved("cubic-out")[15] > 0.7
    assert moved("cubic-in-out")[15] == 0.5


def test_a_curve_that_overshoots_is_held_inside_the_range():
    found = values(
        [
            {"at": 0, "value": 0},
            {"at": 1, "value": 1, "ease": [0.3, 2, 0.7, 2]},
        ]
    )
    assert max(found) == 1
    assert found[-1] == 1
