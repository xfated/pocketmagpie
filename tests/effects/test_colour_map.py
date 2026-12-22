import numpy as np
import pytest
from looks import look_frames, made_filter, through_effect

RAMP = "geq=r='X':g='X':b='X'"
LEVELS = 256
LUMA = np.array([0.2126, 0.7152, 0.0722])
TEAL, ORANGE = "#0b2a3a", "#ffb070"


def rgb(colour: str) -> np.ndarray:
    return np.array([int(colour[n : n + 2], 16) for n in (1, 3, 5)], float)


def ramp(frames: int = 1, **settings) -> np.ndarray:
    made = look_frames(
        "colour_map",
        LEVELS,
        "black",
        frames=frames,
        frame_height=8,
        painted=RAMP,
        **settings,
    )
    return made[:, 4]


def test_a_split_tone_keeps_brightness_and_black():
    toned = ramp(strength=1, shadows="#0000ff", highlights="#ffa000")[0]
    assert np.abs(toned @ LUMA - np.arange(LEVELS)).max() < 8
    default = ramp(strength=1)[0]
    assert np.abs(default @ LUMA - np.arange(LEVELS)).max() < 2
    assert default[0].max() <= 1
    assert default[255].min() >= 254


def test_a_split_tone_tints_shadows_one_way_and_highlights_the_other():
    toned = ramp(strength=1)[0]
    dark, light = toned[60], toned[200]
    assert dark[2] > dark[0] + 4
    assert light[0] > light[2] + 20


def test_balance_above_zero_gives_more_to_the_highlights():
    def warm_from(balance: float) -> int:
        toned = ramp(strength=1, balance=balance)[0]
        cool = np.flatnonzero(toned[:200, 2] > toned[:200, 0])
        return int(cool.max())

    assert warm_from(0.6) < warm_from(0) - 15 < warm_from(-0.6) - 30


def test_a_duotone_runs_from_the_shadow_colour_to_the_highlight_colour():
    made = ramp(way="replace", strength=1, shadows=TEAL, highlights=ORANGE)[0]
    assert np.abs(made[0] - rgb(TEAL)).max() <= 2
    assert np.abs(made[255] - rgb(ORANGE)).max() <= 2
    assert np.abs(made[128] - (rgb(TEAL) + rgb(ORANGE)) / 2).max() <= 4


def test_half_strength_is_half_way():
    full = ramp(way="replace", strength=1)[0]
    half = ramp(way="replace", strength=0.5)[0]
    plain = ramp(way="replace", strength=0)[0]
    assert np.abs(half - (full + plain) / 2).max() <= 1


@pytest.mark.parametrize("way", ["tint", "replace"])
def test_no_strength_is_the_shot(way):
    assert made_filter("colour_map", 64, 64, way=way, strength=0) == "null"


def test_keyed_colours_and_balance_move_on_their_frames():
    keys = [
        {"at": 0, "value": "#ff0000"},
        {"at": 2 / 30, "value": "#0000ff", "ease": "hold"},
    ]
    made = ramp(3, way="replace", strength=1, shadows=keys, highlights=keys)
    assert made[0, 100, 0] > 250 and made[2, 100, 2] > 250
    balance = [{"at": 0, "value": -1}, {"at": 2 / 30, "value": 1}]
    moved = ramp(3, way="replace", strength=1, balance=balance)
    assert moved[2, 128, 0] > moved[0, 128, 0] + 40


@pytest.mark.parametrize("strength", [0.1, 0.8])
@pytest.mark.parametrize("way", ["tint", "replace"])
def test_the_frames_around_the_colours_are_the_shot_to_the_level(way, strength):
    clip = np.random.default_rng(1).integers(0, 256, (30, 64, 64, 3), np.uint8)
    out = through_effect(
        "colour_map", clip, start=10, end=20, way=way, strength=strength
    )
    assert (out[:10] == clip[:10]).all() and (out[20:] == clip[20:]).all()
    assert all((out[n] != clip[n]).mean() > 0.05 for n in range(10, 20))
