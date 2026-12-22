import time

import numpy as np
import pytest
from contracts.checks import FPS, rgb_frames
from looks import (
    SECONDS,
    box,
    frames_match_plain_on_both_sides_of_a_step,
    look_frames,
    made_filter,
)

from pocketmagpie import effects

EDGE = 128
MIDDLE = EDGE // 2
SQUARE = box(EDGE, 0.375, 0.375, 0.25)
RED_FRINGE = {"threshold": 0.75, "size": 0.05, "colour": "#ff3a10", "tint": 1}


def glowed(
    painted: str = SQUARE, edge: int = EDGE, frames: int = 1, **settings
) -> np.ndarray:
    made = look_frames(
        "glow", edge, "black", frames=frames, painted=painted, **settings
    )
    return made[0]


def test_parts_below_the_threshold_do_not_glow():
    grey = box(EDGE, 0.375, 0.375, 0.25, "0x808080")
    untouched = glowed(grey, strength=0)
    assert (glowed(grey, threshold=0.6, strength=1, size=0.1) == untouched).all()
    assert (glowed(grey, threshold=0.2, strength=1, size=0.1) != untouched).any()


def test_a_saturated_colour_does_not_glow_for_one_bright_channel():
    blue = box(EDGE, 0.375, 0.375, 0.25, "blue")
    untouched = glowed(blue, strength=0)
    assert (glowed(blue, threshold=0.5, strength=1, size=0.1) == untouched).all()


def test_halation_is_red_round_a_white_square_and_leaves_it_white():
    frame = glowed(strength=1, **RED_FRINGE)
    red, green, blue = frame[MIDDLE, round(EDGE * 0.375) - 3]
    assert red > 20
    assert red > 3 * green
    assert red > 3 * blue
    assert (frame[MIDDLE, MIDDLE] == 255).all()


def test_no_tint_keeps_the_colour_of_the_light():
    orange = box(EDGE, 0.375, 0.375, 0.25, "0xffa000")
    frame = glowed(orange, threshold=0.3, strength=1, size=0.1, colour="#0000ff")
    red, green, blue = frame[MIDDLE, round(EDGE * 0.375) - 4]
    assert red > green > blue
    assert red > 12


@pytest.mark.parametrize(("angle", "along", "across"), [(0, 1, 0), (90, 0, 1)])
def test_one_streak_spreads_along_its_angle_only(angle, along, across):
    frame = glowed(streaks=1, angle=angle, size=0.3, strength=1)[..., 0]
    away = 36
    assert frame[MIDDLE + across * away, MIDDLE + along * away] > 40
    assert frame[MIDDLE - across * away, MIDDLE - along * away] > 40
    assert frame[MIDDLE + along * away, MIDDLE + across * away] <= 1


@pytest.mark.parametrize(("streaks", "angles"), [(2, (0, 90)), (3, (0, 60, 120))])
def test_more_streaks_make_a_cross_and_a_star(streaks, angles):
    dot = box(EDGE, 0.48, 0.48, 0.05)
    frame = glowed(dot, streaks=streaks, size=0.4, strength=1)[..., 0]

    def at(degrees: float) -> float:
        turn = np.radians(degrees)
        row = round(MIDDLE + 30 * np.sin(turn))
        column = round(MIDDLE + 30 * np.cos(turn))
        return frame[row - 1 : row + 2, column - 1 : column + 2].max()

    between = 180 / streaks / 2
    for angle in angles:
        assert at(angle) > 30
        assert at(angle + 180) > 30
        assert at(angle + between) < 10


@pytest.mark.parametrize("settings", [{"size": 0.1}, {"size": 0.3, "streaks": 1}])
def test_the_light_reaches_the_same_part_of_the_frame_at_two_sizes(settings):
    reaches = []
    for edge in (128, 512):
        square = box(edge, 0.375, 0.375, 0.25)
        row = glowed(square, edge, strength=1, **settings)[edge // 2, edge // 2 :, 0]
        reaches.append(np.flatnonzero(row > 20)[-1] / edge)
    assert reaches[0] == pytest.approx(reaches[1], abs=0.02)
    assert reaches[0] > 0.15


def test_no_strength_is_no_filter_at_all():
    assert made_filter("glow", 64, 64, strength=0) == "null"


@pytest.mark.parametrize(
    ("setting", "before", "after", "others"),
    [
        ("strength", 0.0, 1.0, {}),
        ("threshold", 0.9, 0.2, {}),
        ("size", 0.02, 0.2, {}),
        ("size", 0.05, 0.6, {"streaks": 1}),
        ("tint", 0.0, 1.0, {"colour": "#0000ff"}),
        ("colour", "#ff0000", "#0000ff", {"tint": 1}),
    ],
)
def test_a_key_takes_over_on_its_own_frame(setting, before, after, others):
    given = {"threshold": 0.4, "strength": 1, "painted": box(64, 0.3, 0.3, 0.4)}
    frames_match_plain_on_both_sides_of_a_step(
        "glow", setting, before, after, **given | others
    )


@pytest.mark.parametrize("name", ["glow", "rays", "flare"])
def test_the_same_effect_twice_and_behind_a_mask_still_runs(name, tmp_path):
    settings = dict(effects.EFFECTS[name].examples[1])
    mask = {"mask": {"matte": "wipe", "settings": {}}}
    on = effects.Canvas(66, 38, FPS, 0, SECONDS, tmp_path, 0, FPS, "first")
    uses = [(on, settings | mask), (on._replace(instance="second"), settings | mask)]
    chain = ",".join(
        effects.filters(
            effects.Use(effect=name, **{"from": 0}, to=SECONDS, settings=given), canvas
        )
        for canvas, given in uses
    )
    command = ["-f", "lavfi", "-i", f"testsrc2=s=66x38:r={FPS}:d={SECONDS}"]
    command += ["-vf", f"format=gbrp,{chain}"]
    assert len(rgb_frames(command, 66, 38)) == FPS


def test_keys_on_the_size_of_streaks_cost_about_as_much_as_none(tmp_path):
    def seconds(size: object) -> float:
        began = time.perf_counter()
        glowed(streaks=1, strength=1, size=size, frames=15)
        return time.perf_counter() - began

    keys = [{"at": 0, "value": 0.3}, {"at": 1, "value": 0.6}]
    plain = min(seconds(0.6) for _ in range(2))
    assert min(seconds(keys) for _ in range(2)) < 4 * plain
