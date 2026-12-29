import json
from pathlib import Path

import pytest
import test_transitions
from helpers import pmag
from typer.testing import CliRunner

from pocketmagpie import sheets
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.health import ShortOfMemory
from pocketmagpie.render import Still
from pocketmagpie.state import Busy

trip = test_transitions.trip
folder = test_transitions.folder
CUT = {"transition": "cut"}
WHOLE_REEL = {"from": 0, "to": 1.1}
OVER_IT_ALL = {"clip": "c001", "in": 0, "box": {"width": 1, "height": 1}, **WHOLE_REEL}


def light(folder):
    [draft] = pmag("render", "--draft")["files"]
    return sheets.brightness(folder, load_revision(folder), Path(draft))


def change(folder, **parts):
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(edit | parts))


def test_only_grading_changes_the_light_of_a_reel(folder, monkeypatch):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    plain = light(folder)
    assert plain.draft == pytest.approx(plain.ungraded, abs=0.005)

    change(folder, insets=[OVER_IT_ALL])
    covered = light(folder)
    assert covered.draft == pytest.approx(covered.ungraded, abs=0.005)
    assert abs(covered.draft - plain.draft) > 0.05


@pytest.mark.parametrize(
    "graded", ["clip", "reel", "zone", "inset", "inset zone", "effect"]
)
def test_every_way_to_darken_a_reel_is_measured(folder, monkeypatch, graded):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    dark = {"exposure": -1}
    if graded == "reel":
        pmag("edit", "grade", "--exposure", -1)
    elif graded == "effect":
        change(folder, effects=[{"effect": "tone", "settings": dark, **WHOLE_REEL}])
    elif graded == "inset":
        change(folder, insets=[OVER_IT_ALL | {"grade": dark}])
    elif graded == "inset zone":
        zone = {"key": {"light": [0, 1]}, "grade": dark}
        change(folder, insets=[OVER_IT_ALL | {"zones": [zone]}])
    else:
        clips = json.loads(CliRunner().invoke(app, ["build"]).stdout)["clips"]
        zone = {"key": {"light": [0, 1]}, "grade": dark}
        part = {"grade": dark} if graded == "clip" else {"zones": [zone]}
        change(folder, clips=[clip | part for clip in clips])
    assert "darker" in [entry["what"] for entry in pmag("review-pack")["to_fix"]]


def test_the_light_is_measured_when_an_effect_follows_a_zone(folder, monkeypatch):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    corners = [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]
    zone = {"shape": {"points": corners, "at": 1.1}, "grade": {"exposure": -0.1}}
    clips = json.loads(CliRunner().invoke(app, ["build"]).stdout)["clips"]
    round_it = {
        "effect": "trace",
        "from": 0,
        "to": 0.4,
        "settings": {"around": {"zone": 1}},
    }
    change(folder, clips=[clips[0] | {"zones": [zone]}, clips[1]], effects=[round_it])
    assert light(folder).ungraded > 0


@pytest.mark.parametrize("problem", [Busy, ShortOfMemory])
def test_a_pack_says_when_the_light_could_not_be_measured(folder, monkeypatch, problem):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    pmag("render", "--draft")

    def refuse(*_):
        raise problem("Try again.")

    monkeypatch.setattr(sheets, "render_lock", refuse)
    said = "The light of the draft was not measured. Try again."
    assert said in pmag("review-pack")["warnings"]


def test_a_long_shot_counts_for_more_than_a_short_one(folder, monkeypatch):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    [draft] = pmag("render", "--draft")["files"]
    stills = [Still(Path(draft), 5), Still(Path(draft), 25)]
    first, second = (sheets._average_light([still], 30, [1]) for still in stills)
    assert first != pytest.approx(second, abs=0.02)
    both = sheets._average_light(stills, 30, [3, 1])
    assert both == pytest.approx((3 * first + second) / 4)
