import json

import numpy as np
import pytest
from helpers import fails, pmag, stand_in_words
from test_inset_outline import rendered
from test_insets import (
    GREEN,
    RED,
    area_of,
    box,
    cached_cutout,
    folder,
    shots,
    trip,
)
from test_string_matte import keys
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.keys import moved_in_time

__all__ = ["folder", "trip"]

WHOLE = box(0.5, 0.5, 1, 1)


def upright(**settings):
    return {"matte": "string", "settings": settings}


def level(**settings):
    return {"matte": "string", "settings": {"line": "level"} | settings}


def inset(**more):
    base = {"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": WHOLE}
    return base | {"matte": upright()} | more


def green(frames):
    pixels = np.asarray(frames, int)
    return (pixels[..., 1] > 80) & (pixels[..., 0] < 80) & (pixels[..., 2] < 80)


def test_an_inset_shows_only_where_both_mattes_are_white_and_is_outlined_there(folder):
    frames = rendered(shots(inset(within=level(), outline={"width": 0.02})))
    height, width = frames.shape[1:3]
    shown = frames[12]
    low, high, left, right = height * 3 // 4, height // 4, width // 4, width * 3 // 4
    assert green(shown)[low, right]
    assert not green(shown)[[low, high, high], [left, left, right]].any()
    assert (shown[height // 2 + 1, right] > 180).all()
    assert (shown[low, width // 2 + 1] > 180).all()
    assert not (shown[height // 2 + 1, left] > 180).all()
    assert not (shown[high, width // 2 + 1] > 180).all()


def test_within_also_limits_a_cut_out(folder):
    cached_cutout(folder, (0.5, 0.5), area_of(0.4, 0.25, 0.6, 0.75))
    pieces = [{"at": [0.5, 0.5], "lands": 0.2}]
    cut_out = {"matte": "subject", "settings": {"pieces": pieces}}
    above_the_line = level() | {"invert": True}
    frames = rendered(shots(inset(matte=cut_out, within=above_the_line, freeze=True)))
    height, width = frames.shape[1:3]
    shown = green(frames[12])
    assert shown[int(0.45 * height), width // 2]
    assert not shown[int(0.55 * height), width // 2]
    assert not shown[int(0.45 * height), width // 10]


def test_both_mattes_keep_their_time_in_an_inset_that_runs_over_a_cut(folder):
    moving = inset(
        matte=upright(rest=keys((0.2, 0), (0.8, 1))),
        within=level(rest=keys((0.2, 0), (0.8, 1))),
    )
    over_a_cut = green(rendered(shots(moving)))
    one_shot = shots(moving) | {"clips": [{"clip": RED, "in": 1, "until": 1.1}]}
    encoder_noise = 100
    apart = green(rendered(one_shot)) != over_a_cut
    assert apart.sum(axis=(1, 2)).max() < encoder_noise
    assert over_a_cut[20].sum() > encoder_noise


def test_words_of_a_text_matte_that_arrive_later_keep_their_time_over_a_cut(
    folder, drawn, monkeypatch
):
    stand_in_words(
        monkeypatch, (0.1, 0.3, 0.3, 0.4), (0.6, 0.3, 0.3, 0.4), last_from_frame=12
    )
    words = {"words": "I I", "font": "Helvetica", "size": 0.3}
    moving = inset(
        matte={"matte": "text", "settings": words | {"piece": "word", "gap": 0.4}}
    )
    over_a_cut = green(rendered(shots(moving)))
    one_shot = shots(moving) | {"clips": [{"clip": RED, "in": 1, "until": 1.1}]}
    encoder_noise = 100
    apart = green(rendered(one_shot)) != over_a_cut
    assert apart.sum(axis=(1, 2)).max() < encoder_noise
    assert over_a_cut[22].sum() - over_a_cut[14].sum() > encoder_noise


@pytest.mark.parametrize(
    ("more", "says"),
    [
        ({"matte": None}, "within needs a matte"),
        (
            {
                "within": {
                    "matte": "subject",
                    "settings": {"pieces": [{"at": [0.5, 0.5], "lands": 0.3}]},
                }
            },
            "swap",
        ),
        ({"within": upright(x=keys((0.1, 0.2), (0.6, 0.8)))}, "inset's time"),
        ({"within": {"matte": "wipe", "soft": 0.1}, "outline": {}}, "soft"),
    ],
)
def test_a_within_that_cannot_be_drawn_is_refused(folder, more, says):
    refusal = fails("build", json.dumps(shots(inset(within=level()) | more)))
    assert says in refusal
    assert "Fix: " in refusal


def test_within_comes_back_from_what_build_prints(folder):
    built = pmag("build", json.dumps(shots(inset(within=level()))))
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["within"]["matte"] == "string"
    assert pmag("build", printed)["revision"] == built["revision"]


def test_a_technique_moves_the_key_times_inside_within_but_not_its_pace():
    def fragment(at):
        settings = {"x": keys((at, 0.2)), "from": 0.2, "to": 0.8}
        return [{"within": {"matte": "wipe", "settings": settings}}]

    moved = moved_in_time(fragment(5.5), lambda time: time - 5)
    assert moved == fragment(0.5)
