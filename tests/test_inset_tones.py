import json

import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag
from test_insets import (
    FPS,
    GRADIENT,
    GREEN,
    RED,
    STEPS,
    WHOLE,
    draft_frames,
    folder,
    shots,
    trip,
)

from pocketmagpie.effects.base import Mask, drawn_matte

__all__ = ["folder", "trip"]

BRIGHT = {"matte": "tones", "settings": {"light": [0.5, 1], "soft": 0.02}}
ZOOM = {
    "move": "frame",
    "settings": {"zoom": [{"at": 0.2, "value": 1}, {"at": 0.5, "value": 1.6}]},
}
SHOWN = slice(round(0.25 * FPS), round(0.45 * FPS))
OPEN = {"matte": "wipe", "settings": {"from": 1}}
CLEANED = BRIGHT | {"settings": BRIGHT["settings"] | {"specks": 0.01, "holes": 0.01}}


def inset(**more):
    whole = {"clip": GRADIENT, "in": 0.5, "from": 0.2, "to": 0.5, "box": WHOLE}
    return whole | more


def drawn(**more):
    pmag("build", json.dumps(shots(inset(**more))))
    return draft_frames()[SHOWN].astype(int)


def agreement(picture, filled):
    light = picture.mean(axis=-1)
    clear = np.abs(light - 128) > 40
    assert clear.mean() > 0.3
    is_filled = filled.min(axis=-1) > 128
    return (is_filled == (light > 128))[clear].mean()


@pytest.mark.parametrize(
    "more",
    [
        {},
        {"window": True},
        {"speed": 2, "reverse": True},
        {"speed": 0.5},
        {"moves": [ZOOM]},
        {"moves": [{"move": "shake", "settings": {"amount": 0.03}}]},
        {"steady": {"smoothing": 0.5, "edges": "zoom"}},
    ],
    ids=["plain", "window", "backwards", "slow", "zoom", "shake", "steady"],
)
def test_the_bright_parts_of_the_picture_show_wherever_it_moves(folder, more):
    picture = drawn(**more)
    filled = drawn(**more, fill="white", matte=BRIGHT)

    assert agreement(picture, filled) > 0.98


@pytest.mark.parametrize(
    "more",
    [
        {"matte": OPEN, "within": BRIGHT},
        {"matte": OPEN, "within": CLEANED, "speed": 0.5},
    ],
    ids=["plain", "cleaned and slow"],
)
def test_tones_can_limit_another_matte(folder, more):
    picture = drawn(speed=more.get("speed", 1))
    filled = drawn(fill="white", **more)

    assert agreement(picture, filled) > 0.98


WIDE, HIGH = 200, 100


def picked_matte(tmp_path, white, **settings):
    source, out = tmp_path / "in.gray", tmp_path / "out.gray"
    source.write_bytes(white.astype(np.uint8).tobytes())
    mask = Mask(matte="tones", settings={"light": [0.5, 1], "soft": 0.3, **settings})
    chain = drawn_matte(mask, (WIDE, HIGH), FPS, 1, tmp_path)
    raw = ["-f", "rawvideo", "-pix_fmt", "gray"]
    ffmpeg(
        *("-y", *raw, "-s", f"{WIDE}x{HIGH}", "-i", source),
        *("-filter_complex", f"[0:v]format=rgb24,{chain}[v]", "-map", "[v]"),
        *(*raw, out),
    )
    return np.fromfile(out, np.uint8).reshape(HIGH, WIDE)


SKY = (slice(0, 40), slice(0, WIDE))
TWIG = (slice(40, 70), slice(50, 52))
SPECK = (slice(70, 73), slice(120, 123))
HOLE = (slice(15, 18), slice(100, 103))


def a_sky_with_a_twig_a_speck_and_a_hole():
    white = np.zeros((HIGH, WIDE), np.uint8)
    white[SKY] = white[TWIG] = white[SPECK] = 255
    white[HOLE] = 0
    return white


def test_specks_go_and_a_thin_part_on_a_thick_one_stays(tmp_path):
    found = picked_matte(tmp_path, a_sky_with_a_twig_a_speck_and_a_hole(), specks=0.05)

    assert found[SPECK].max() == 0
    assert found[TWIG].min() == 255
    assert found[0].min() == 255 and found[:30, 0].min() == 255
    assert found[HOLE].max() == 0


def test_holes_are_filled_and_specks_stay(tmp_path):
    found = picked_matte(tmp_path, a_sky_with_a_twig_a_speck_and_a_hole(), holes=0.05)

    assert found[HOLE].min() == 255
    assert found[SPECK].min() == 255
    assert found[80:].max() == 0


@pytest.mark.parametrize(("grow", "rows"), [(0.003, 41), (-0.003, 39), (0, 40)])
def test_grow_moves_the_edge(tmp_path, grow, rows):
    white = np.zeros((HIGH, WIDE), np.uint8)
    white[SKY] = 255

    found = picked_matte(tmp_path, white, grow=grow)

    assert np.flatnonzero(found[:, 0] > 127).tolist() == list(range(rows))


def test_cleaning_keeps_a_soft_edge_soft(tmp_path):
    white = np.zeros((HIGH, WIDE), np.uint8)
    white[SKY] = 255
    white[40] = 110
    soft = picked_matte(tmp_path, white)

    cleaned = picked_matte(tmp_path, white, specks=0.05, holes=0.05)

    assert 10 < soft[40, 0] < 245
    assert np.array_equal(cleaned, soft)


def test_the_clean_up_is_saved_and_drawn_only_when_asked_for(tmp_path):
    plain = Mask(matte="tones", settings={"light": [0.5, 1]})
    zeros = Mask(matte="tones", settings=plain.settings | {"specks": 0, "grow": 0})

    assert not {"specks", "holes", "grow"} & set(zeros.settings)
    assert "split" not in drawn_matte(zeros, (WIDE, HIGH), FPS, 1, tmp_path)


def test_a_grade_does_not_move_the_edge(folder):
    plain = drawn(fill="white", matte=BRIGHT)
    pmag("edit", "grade", "--exposure", "-1.5")
    dark = drawn(fill="white", matte=BRIGHT, grade={"exposure": -1})

    same = (plain.min(axis=-1) > 60) == (dark.min(axis=-1) > 60)
    assert same.mean() > 0.99


def test_inverted_it_hides_one_colour(folder):
    red = {"matte": "tones", "settings": {"hue": [340, 20], "saturation": [0.5, 1]}}
    shown = drawn(clip=GREEN, matte=red | {"invert": True})
    hidden = drawn(clip=RED, matte=red | {"invert": True}, fill="white")

    assert shown[:, 160, 90, 1].min() > 90
    assert hidden[..., 1].max() < 60


def test_the_matte_follows_the_picture_over_a_cut(folder):
    pmag(
        "build",
        json.dumps(shots(inset(clip=STEPS, **{"in": 0.1}, to=0.8, matte=BRIGHT))),
    )
    middle = draft_frames()[:, 160, 90].astype(int)
    grey = np.ptp(middle, axis=-1) < 30

    first = int(np.argmax(grey))
    assert round(0.2 * FPS) < first < round(0.8 * FPS)
    assert grey[first : round(0.8 * FPS)].all()


BAR_BOX = {"x": 0.5, "y": 0.05, "width": 1, "height": 0.1}


@pytest.mark.parametrize(
    ("behind", "more"),
    [
        ("black", {}),
        ("black", {"window": True}),
        ("black", {"window": True, "box": BAR_BOX}),
        ("#101010", {"window": True, "box": BAR_BOX}),
        ("blur", {}),
    ],
)
def test_the_bars_around_a_fitted_picture_are_not_part_of_it(folder, behind, more):
    fitted = {"reels_vertical": {"mode": "fit", "behind": behind}}
    everything = {"matte": "tones", "settings": {"light": [0, 0.99]}}
    frames = drawn(**more, crops=fitted, fill="white", matte=everything)

    assert frames[:, 4:12].min(axis=-1).max() < 8


@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"matte": {"matte": "tones"}}, "picks everything"),
        ({"matte": BRIGHT, "matte_over": "frame"}, "matte_over"),
        ({"matte": BRIGHT, "within": BRIGHT}, "one tones matte"),
        ({"matte": OPEN, "within": BRIGHT, "matte_over": "frame"}, "matte_over"),
        (
            {
                "matte": OPEN,
                "within": BRIGHT | {"cells": {"columns": 4, "rows": 4}},
            },
            "cells",
        ),
        ({"matte": BRIGHT | {"cells": {"columns": 4, "rows": 4}}}, "cells"),
        ({"matte": BRIGHT, "shadow": {"ground": {}}}, "leave out ground"),
        (
            {"matte": {"matte": "wipe"}, "within": BRIGHT, "shadow": {"ground": {}}},
            "leave out ground or within",
        ),
        (
            {
                "matte": {
                    "matte": "tones",
                    "settings": {"light": [0, 1], "way": "close"},
                }
            },
            "leave the pace out",
        ),
    ],
)
def test_what_tones_cannot_do_is_refused(folder, more, says):
    assert says in fails("build", json.dumps(shots(inset(**more))))
