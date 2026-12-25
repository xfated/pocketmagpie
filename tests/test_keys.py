import random

import numpy as np
import pytest
from contracts.checks import decode, decode_gray, source
from pydantic import ValidationError

from pocketmagpie import edit, effects, mattes, transitions
from pocketmagpie.keys import (
    UNIT,
    Key,
    Keyed,
    Settle,
    ease_rises,
    eased_value,
    expression,
    on_frames,
    sendcmd_script,
)
from pocketmagpie.song import Beats
from pocketmagpie.timing import clip_time, speed_at

FPS = 30


def put(*keys, name="opacity"):
    return {"picture": "logo", name: list(keys)}


def refused(settings, **kwargs):
    with pytest.raises((ValidationError, ValueError)) as caught:
        effects.check("overlay", settings, **kwargs)
    return str(caught.value)


def values(keys, frames=31):
    keys = [Key.model_validate(key) for key in keys]
    return [
        round(v / 255, 2)
        for v in decode_gray(
            f"255*({expression(keys, FPS, UNIT, variable='T')})", frames
        )
    ]


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (
            put({"at": 2, "value": 0}, {"at": 1, "value": 1}),
            "key 2 (at 1): out of order",
        ),
        (
            put({"at": 1, "value": 0}, {"at": 1, "value": 1}),
            "key 2 (at 1): at the same time as key 1",
        ),
        (put({"at": 1, "value": 2}), "key 1 (at 1): value 2 is outside 0 to 1"),
        (put({"at": 1, "value": 1, "ease": "bounce"}), "ease"),
        (put({"at": 1, "value": 1, "ease": [2, 0, 1, 1]}), "x1 and x2"),
        ({"picture": "logo", "x": 3}, "must be from 0 to 1"),
    ],
)
def test_wrong_keys_are_refused_with_the_key_named(library, settings, message):
    assert message in refused(settings)


def test_keys_outside_the_effects_time_are_refused_with_the_key_named(library):
    settings = put({"at": 1, "value": 0}, {"at": 5, "value": 1})
    assert "opacity: key 2 (at 5) is outside the effect's time, 1 to 4" in refused(
        settings, within=(1, 4, FPS)
    )
    assert (
        effects.check("overlay", settings, within=(1, 5, FPS))["opacity"][1]["at"] == 5
    )


def test_a_key_on_the_same_frame_as_the_effects_edge_is_inside_it(library):
    beats = Beats([0, 0.517, 1.034, 1.551, 2.068], FPS, 2)
    settings = put({"at": "1b", "value": 0.2}, {"at": "3b", "value": 0.8}, name="x")
    first, last = 16 / FPS, 47 / FPS
    saved = effects.check("overlay", settings, beats=beats, within=(first, last, FPS))
    assert [key["value"] for key in saved["x"]] == [0.2, 0.8]


def test_a_key_may_be_a_beat(library):
    beats = Beats([0, 0.5, 1.0], FPS, 2)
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


@pytest.mark.parametrize("ease", ["linear", "hold", "smooth"])
def test_many_keys_on_one_setting_are_all_drawn(ease):
    heights = [number * 7 % 11 / 10 for number in range(150)]
    keys = [
        {"at": number / FPS, "value": height, "ease": ease}
        for number, height in enumerate(heights)
    ]
    assert values(keys, len(keys)) == heights


def test_a_curve_that_overshoots_is_held_inside_the_range():
    found = values(
        [
            {"at": 0, "value": 0},
            {"at": 1, "value": 1, "ease": [0.3, 2, 0.7, 2]},
        ]
    )
    assert max(found) == 1
    assert found[-1] == 1


def planned(use, length=3):
    problems = []
    found = edit._effects(edit.Plan(effects=[use]), length, BEATS, problems)
    return found, problems


BEATS = Beats([0, 0.517, 1.034, 1.551, 2.068], FPS, 2)


def test_keys_on_the_beats_that_bound_an_effect_are_inside_it(library):
    keys = [{"at": "1b", "value": 0.2}, {"at": "3b", "value": 0.8}]
    use = {
        "effect": "overlay",
        "from": "1b",
        "to": "3b",
        "settings": put(*keys, name="x"),
    }
    found, problems = planned(use)
    assert problems == []
    assert (found[0].from_, found[0].to) == pytest.approx(
        (16 / FPS, 47 / FPS), abs=1e-6
    )


def test_from_and_to_fall_on_the_same_frame_as_a_key_at_that_time(library):
    use = {
        "effect": "overlay",
        "from": 0.25,
        "to": 0.75,
        "settings": {"picture": "logo"},
    }
    found, _ = planned(use)
    assert (found[0].from_, found[0].to) == pytest.approx((7 / FPS, 22 / FPS), abs=1e-6)


def blurred(filters: str, frames: int = 30) -> list:
    chain = f"fps={FPS},format=gbrp,{filters}"
    return decode([*source("a", frames), "-vf", chain]).tolist()


def sent_for(keys, frames, target, options, bounds):
    value_on = on_frames(keys, FPS, bounds)
    return sendcmd_script(
        frames, FPS, target, lambda frame: dict.fromkeys(options, value_on(frame))
    )


def keyed_blur(name, value):
    keys = [Key(at=10 / FPS, value=2), Key(at=20 / FPS, value=value, ease="hold")]
    sent = sent_for(keys, range(30), f"gblur@{name}", ["sigma", "sigmaV"], Keyed(0, 20))
    return f"sendcmd=c='{sent}',gblur@{name}=sigma=2:sigmaV=2"


def plain_blur(sigma):
    return f"gblur=sigma={sigma}:sigmaV={sigma}"


def test_a_blur_keyed_by_sendcmd_equals_a_plain_blur_from_the_key_on():
    keyed = blurred(keyed_blur("effect0", 8))
    assert keyed[20:] == blurred(plain_blur(8))[20:]
    assert keyed[:20] == blurred(plain_blur(2))[:20]


def test_sendcmd_lines_go_on_the_frame_of_each_key_and_only_where_the_value_changes():
    sent = sent_for(
        [Key(at=0.5, value=0), Key(at=1, value=1)],
        range(10, 40),
        "gblur@x",
        ["sigma"],
        Keyed(0, 1),
    )
    lines = sent.split(";")
    assert lines[0] == f"{(10 - 0.5) / FPS:.6f} gblur@x sigma 0.000000"
    assert len({line.split()[0] for line in lines}) == len(lines) == 16


def test_two_uses_of_one_tool_do_not_move_each_other():
    both = f"{keyed_blur('effect0', 8)},{keyed_blur('effect1', 2)}"
    moved = blurred(both)
    assert moved[25] == blurred(f"{plain_blur(8)},{plain_blur(2)}")[25]
    assert moved[25] != blurred(f"{plain_blur(8)},{plain_blur(8)}")[25]


def settled(ease, frames=300):
    return [eased_value(ease, n / frames) for n in range(frames + 1)]


@pytest.mark.parametrize("part", [0.01, 0.1, 0.5])
def test_a_settling_ease_passes_its_target_by_that_part_and_ends_exactly_on_it(part):
    found = settled(Settle(settle=part))
    assert found[0] == 0 and found[-1] == 1
    assert max(found) == pytest.approx(1 + part, abs=0.004)
    assert found[-30:] == pytest.approx([1] * 30, abs=0.02)


@pytest.mark.parametrize("part", [0, 0.6])
def test_a_settle_outside_a_hundredth_to_a_half_is_refused(library, part):
    ease = {"settle": part}
    assert "settle" in refused(put({"at": 1, "value": 1, "ease": ease}))


def test_a_settling_key_is_held_inside_the_range():
    found = values(
        [{"at": 0, "value": 0}, {"at": 1, "value": 1, "ease": {"settle": 0.3}}]
    )
    assert max(found) == 1
    assert found[-1] == 1


SETTLE = {"settle": 0.1}


@pytest.mark.parametrize(
    ("check", "name", "settings"),
    [
        (transitions.check, "slide", {"ease": SETTLE}),
        (transitions.check, "tear", {"ease": SETTLE}),
        (transitions.check, "push", {"ease": SETTLE}),
        (transitions.check, "zoom", {"ease": SETTLE}),
        (transitions.check, "mix", {"ease": SETTLE}),
        (transitions.check, "dip", {"ease": SETTLE}),
        (effects.check, "fade", {"way": "in", "ease": SETTLE}),
        (mattes.check, "wipe", {"ease": SETTLE}),
    ],
)
def test_a_settle_is_refused_where_passing_the_end_would_show(check, name, settings):
    with pytest.raises(ValidationError, match="settle passes its end"):
        check(name, settings)


def test_a_settling_speed_never_leaves_the_speeds_of_its_keys():
    speed = [Key(at=0, value=2), Key(at=1, value=0.1, ease=Settle(settle=0.5))]
    found = [speed_at(speed, n / 100) for n in range(101)]
    assert min(found) == 0.1 and max(found) == 2


def smooth_keys(*points):
    return [Key(at=at, value=value, ease="smooth") for at, value in points]


def test_smooth_keys_up_and_down_draw_a_throwing_arc():
    height = on_frames(smooth_keys((0, 0.2), (1, 0.8), (2, 0.2)), FPS, UNIT)

    for frame in range(2 * FPS + 1):
        thrown = 0.8 - 0.6 * (frame / FPS - 1) ** 2
        assert height(frame) == pytest.approx(thrown, abs=0.002)


def test_smooth_keys_turn_without_a_corner_or_a_stop():
    times = 0, 1, 1.5, 2.5
    across = smooth_keys(*zip(times, (0.2, 0.8, 0.8, 0.3), strict=True))
    down = smooth_keys(*zip(times, (0.2, 0.2, 0.8, 0.7), strict=True))
    x, y = (on_frames(keys, 1000, UNIT) for keys in (across, down))

    def step(first, last):
        return np.array([x(last) - x(first), y(last) - y(first)])

    for key in range(4):
        at = round(times[key] * 1000)
        assert (x(at), y(at)) == pytest.approx((across[key].value, down[key].value))
    for at in (1000, 1500):
        before, after = step(at - 10, at), step(at, at + 10)
        assert np.linalg.norm(before) > 0.003
        assert before == pytest.approx(after, abs=0.0006)


def test_a_smooth_curve_that_swings_wide_is_held_inside_the_range():
    on = on_frames(smooth_keys((0, 0.2), (1, 1), (2, 1), (3, 0)), FPS, UNIT)

    assert max(on(frame) for frame in range(3 * FPS)) == 1


def test_a_short_gap_beside_a_long_one_does_not_fling_a_smooth_curve_away():
    on = on_frames(
        smooth_keys((0, 0.4), (5, 0.5), (5.05, 0.55), (10, 0.5)), FPS, Keyed(-9, 9)
    )
    drawn = [on(frame) for frame in range(10 * FPS)]

    assert min(drawn) > 0.35 and max(drawn) < 0.65


def test_smooth_joins_only_the_keys_that_have_it():
    keys = [
        Key(at=0, value=0),
        Key(at=1, value=1, ease="hold"),
        Key(at=2, value=0.5, ease="smooth"),
    ]
    on = on_frames(keys, FPS, UNIT)

    assert on(FPS - 1) == 0
    assert on(round(1.5 * FPS)) == pytest.approx(0.75)


def test_smooth_speed_keys_play_the_footage_under_their_curve():
    speed = smooth_keys((0, 1), (1, 3), (2, 1))

    assert clip_time(speed, 2) == pytest.approx(2 + 2 * 2 * 2 / 3, abs=0.01)


def test_the_page_gets_finer_pieces_for_curves_and_settles_only():
    assert len(ease_rises("cubic-in")) == 16
    for ease in [[0.2, 0.9, 0.3, 1], Settle(settle=0.2)]:
        rises = ease_rises(ease)
        assert len(rises) == 64
        assert sum(rises) == pytest.approx(1)


def test_sendcmd_and_expression_give_the_same_value_for_every_ease():
    rng = random.Random(7)
    eases = ["linear", "cubic-in", "cubic-out", "cubic-in-out", "hold", "smooth"]
    for _ in range(40):
        curve = [rng.random(), rng.uniform(-1, 2), rng.random(), rng.uniform(-1, 2)]
        eases_of_keys = rng.choices(
            [*eases, curve, {"settle": rng.uniform(0.01, 0.5)}], k=2
        )
        keys = [Key(at=5 / FPS, value=rng.random())] + [
            Key(at=at / FPS, value=rng.random(), ease=ease)
            for at, ease in zip((12, 25), eases_of_keys, strict=True)
        ]
        sent = sent_for(keys, range(31), "x", ["v"], UNIT)
        sent_values = {}
        for line in sent.split(";"):
            when, value = line.split(" ", 1)[0], line.rsplit(" ", 1)[1]
            sent_values[round(float(when) * FPS + 0.5)] = float(value)
        drawn = decode_gray(f"255*({expression(keys, FPS, UNIT, variable='T')})", 31)
        held = 0.0
        for frame in range(31):
            held = sent_values.get(frame, held)
            assert abs(held - drawn[frame] / 255) < 0.005


HOLD_RED = [{"at": 0, "value": "white"}, {"at": 1, "value": "#ff0000", "ease": "hold"}]


@pytest.mark.parametrize(
    ("colour", "message"),
    [
        ([], "keys must not be empty"),
        (
            [{"at": 2, "value": "white"}, {"at": 1, "value": "black"}],
            "key 2 (at 1): out of order",
        ),
        (
            [{"at": 1, "value": "white"}, {"at": 1, "value": "black"}],
            "key 2 (at 1): at the same time as key 1",
        ),
    ],
)
def test_wrong_colour_keys_are_refused_with_the_key_named(library, colour, message):
    with pytest.raises((ValidationError, ValueError)) as caught:
        effects.check("flat", {"colour": colour})
    assert message in str(caught.value)


def test_colour_keys_outside_the_effects_time_are_refused(library):
    with pytest.raises(ValueError, match=r"colour: key 2 \(at 1\) is outside"):
        effects.check("flat", {"colour": HOLD_RED}, within=(0, 0.5, FPS))
    assert effects.check("flat", {"colour": HOLD_RED}, within=(0, 1, FPS))
