import json
from pathlib import Path

import pytest
import test_transitions
from helpers import pmag
from typer.testing import CliRunner

from pocketmagpie.assemble import Clip, Revision
from pocketmagpie.cli import app
from pocketmagpie.project import ProjectSettings
from pocketmagpie.sheets import MAX_STILLS, moment_frames, spread_frames

FPS = 30

trip = test_transitions.trip
folder = test_transitions.folder
two_shots = test_transitions.two_shots


def test_a_review_pack_has_the_draft_its_sheets_and_the_edit(
    folder, monkeypatch, drawn
):
    mix = {"transition": "mix", "length": 0.2}
    two_shots(folder, monkeypatch, mix)
    words = {
        "words": "Hello there",
        "font": "DejaVu Sans",
        "size": 0.1,
        "colour": "white",
    }
    effect = {"effect": "text", "from": 0.6, "to": 0.9, "settings": words}
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(edit | {"effects": [effect]}))
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)

    pack = pmag("review-pack")

    assert pack["revision"] == "4a"
    assert pack["length"] == pytest.approx(1.1)
    assert pack["video"] == pmag("render", "--draft")["files"][0]
    assert pack["warnings"] == []
    assert Path(pack["shots_sheet"]).exists()
    assert Path(pack["moments_sheet"]["file"]).exists()
    assert Path(pack["moments_sheet"]["file"]).name.startswith("review")
    assert pack["moments_sheet"]["times"] == [0, 0.5, 0.733, 1.067]
    assert pack["edit"] == printed
    assert "Hello there" in json.dumps(pack["edit"])
    assert pack["open_comments"] == []


def test_the_moments_are_sorted_on_frames_without_repeats_and_never_too_many():
    assert spread_frames([20, 5, 20, 0, 33]) == [0, 5, 20, 33]
    many = list(range(0, 400, 3))
    chosen = spread_frames(many)
    assert len(chosen) == MAX_STILLS
    assert chosen[0] == many[0] and chosen[-1] == many[-1]
    assert chosen == sorted(set(chosen))
    assert len(spread_frames(many[:MAX_STILLS])) == MAX_STILLS


def test_only_open_comments_are_in_the_pack(folder, monkeypatch):
    two_shots(folder, monkeypatch, {"transition": "cut"})
    pmag("comment", "too slow", "--at", 0.2)
    pmag("comment", "fine now", "--at", 0.8)
    pmag("comments", "--done", 2, "--note", "changed")
    texts = [each["text"] for each in pmag("review-pack")["open_comments"]]
    assert texts == ["too slow"]


def reel(lengths, thens, effects=()):
    clips = [
        Clip.model_validate(
            {
                "slot": slot,
                "shot": f"s{slot}",
                "file": "f",
                "in": 0,
                "out": length,
                "why": "",
                "then": then,
            }
        )
        for slot, (length, then) in enumerate(zip(lengths, thens, strict=True), 1)
    ]
    return Revision(
        alternative="a",
        revision=1,
        parent=None,
        command="build",
        settings=ProjectSettings.model_validate({}),
        clips=clips,
        effects=list(effects),
    )


def test_a_cut_adds_no_moment_and_an_odd_window_is_cut_on_a_whole_frame():
    cut = {"transition": "cut"}
    mix = {"transition": "mix", "length": 0.1}
    found = moment_frames(reel([0.5, 0.5, 0.5], [cut, mix, cut]), FPS)
    assert found == [0, 30, 44]
    assert all(isinstance(frame, int) for frame in found)


def test_a_window_after_the_cut_of_a_short_last_shot_stays_on_the_reel():
    mix = {"transition": "mix", "length": 0.2, "align": "after"}
    last = {"transition": "cut"}
    assert moment_frames(reel([0.5, 0.1], [mix, last]), FPS) == [0, 17]


def test_an_effect_is_shown_to_the_end_of_the_reel_and_never_past_it():
    cut = {"transition": "cut"}
    late = {"effect": "fade", "from": 0.5, "to": 100, "settings": {}}
    past = {"effect": "fade", "from": 5, "to": 6, "settings": {}}
    found = moment_frames(reel([0.5, 0.5], [cut, cut], [late, past]), FPS)
    assert found == [0, 22, 29]


def test_the_plain_answer_is_a_few_lines_that_end_with_the_open_comments(
    folder, monkeypatch
):
    two_shots(folder, monkeypatch, {"transition": "cut"})
    pmag("comment", "too slow", "--at", 0.2)
    lines = CliRunner().invoke(app, ["review-pack"]).stdout.splitlines()
    assert lines[0] == "Revision 2a, 1.10 s"
    assert [Path(line).suffix for line in lines[1:4]] == [".jpg", ".jpg", ".mp4"]
    assert lines[-1] == "1 open comments"
