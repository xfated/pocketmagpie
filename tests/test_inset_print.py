import json

import numpy as np
from helpers import fails, pmag
from test_inset_outline import AT, ROW, rendered, split_screen
from test_insets import GRADIENT, box, folder, shots, trip
from typer.testing import CliRunner

from pocketmagpie.cli import app

__all__ = ["folder", "trip"]

PRINT = {"size": 0.04, "ink": "black", "paper": "white", "grey": 0.4, "detail": 0.5}
PRINT |= {"contrast": 0.6}


def whole(clip=GRADIENT, **more):
    inset = {"clip": clip, "in": 0, "from": 0.2, "to": 0.8, "window": False}
    return shots(inset | {"box": box(0.5, 0.5, 1, 1)} | more)


def extreme_share(pixels):
    level = np.asarray(pixels, float).mean(axis=-1)
    return ((level < 60) | (level > 200)).mean()


def test_the_print_of_an_inset_is_the_print_of_a_whole_shot(folder):
    by_inset = rendered(whole(print=PRINT))[AT].astype(int)
    effect = {"effect": "halftone", "from": 0.2, "to": 0.8, "settings": PRINT}
    by_effect = rendered(whole() | {"effects": [effect]})[AT].astype(int)
    assert extreme_share(by_inset) > 0.2
    assert np.abs(by_inset - by_effect).mean() < 4


def test_only_the_inset_is_printed_and_from_its_first_frame(folder):
    plan = split_screen(print=PRINT, matte=None)
    plain = rendered(split_screen(matte=None))
    printed = rendered(plan)
    assert np.abs(printed[AT, :40].astype(int) - plain[AT, :40]).max() <= 4
    for number in (6, AT, 23):
        middle = printed[number, ROW - 40 : ROW + 40, 70:110]
        assert np.abs(middle.astype(int) - plain[number, ROW, 90]).mean() > 30


def test_a_print_comes_back_from_what_build_prints(folder):
    built = pmag("build", json.dumps(split_screen(print={})))
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["print"] == {}
    assert pmag("build", printed)["revision"] == built["revision"]
    pmag("build", json.dumps(split_screen()))
    assert "print" not in CliRunner().invoke(app, ["build"]).stdout


def test_a_print_of_paint_is_refused(folder):
    plan = whole(freeze=True, paint={}, print={})
    assert "print is not allowed with paint" in fails("build", json.dumps(plan))


def test_a_print_of_a_fill_is_refused(folder):
    plan = whole(fill="white", print={})
    assert "print is not allowed with fill. Fix: " in fails("build", json.dumps(plan))
