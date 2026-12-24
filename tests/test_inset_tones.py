import json

import numpy as np
import pytest
from helpers import fails, pmag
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

__all__ = ["folder", "trip"]

BRIGHT = {"matte": "tones", "settings": {"light": [0.5, 1], "soft": 0.02}}
ZOOM = {
    "move": "frame",
    "settings": {"zoom": [{"at": 0.2, "value": 1}, {"at": 0.5, "value": 1.6}]},
}
SHOWN = slice(round(0.25 * FPS), round(0.45 * FPS))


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
        ({"matte": {"matte": "wipe"}, "within": BRIGHT}, "swap matte and within"),
        ({"matte": BRIGHT | {"cells": {"columns": 4, "rows": 4}}}, "cells"),
        ({"matte": BRIGHT, "shadow": {"ground": {}}}, "leave out ground"),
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
