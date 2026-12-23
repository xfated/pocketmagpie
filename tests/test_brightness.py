import json
from pathlib import Path

import pytest
import test_transitions
from helpers import pmag
from typer.testing import CliRunner

from pocketmagpie import sheets
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.state import Busy

trip = test_transitions.trip
folder = test_transitions.folder
CUT = {"transition": "cut"}
WHOLE_REEL = {"from": 0, "to": 1.1}


def light(folder):
    [draft] = pmag("render", "--draft")["files"]
    return sheets.brightness(folder, load_revision(folder), Path(draft))


def change(folder, **parts):
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    pmag("build", json.dumps(edit | parts))


def test_only_grading_changes_the_light_of_a_reel(folder, monkeypatch):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    ungraded = light(folder)
    assert ungraded.draft == pytest.approx(ungraded.as_filmed, abs=0.005)

    over_it_all = {
        "clip": "c001",
        "in": 0,
        "box": {"width": 1, "height": 1},
        **WHOLE_REEL,
    }
    change(folder, insets=[over_it_all])
    covered = light(folder)
    assert covered.draft == pytest.approx(covered.as_filmed, abs=0.005)
    assert abs(covered.draft - ungraded.draft) > 0.05


@pytest.mark.parametrize("graded", ["clip", "reel", "zone", "effect"])
def test_every_way_to_darken_a_reel_is_measured(folder, monkeypatch, graded):
    test_transitions.two_shots(folder, monkeypatch, CUT)
    dark = {"exposure": -1}
    if graded == "reel":
        pmag("edit", "grade", "--exposure", -1)
    elif graded == "effect":
        change(folder, effects=[{"effect": "tone", "settings": dark, **WHOLE_REEL}])
    else:
        clips = json.loads(CliRunner().invoke(app, ["build"]).stdout)["clips"]
        zone = {"key": {"light": [0, 1]}, "grade": dark}
        part = {"grade": dark} if graded == "clip" else {"zones": [zone]}
        change(folder, clips=[clip | part for clip in clips])
    assert "darker" in [entry["what"] for entry in pmag("review-pack")["to_fix"]]


def test_the_light_is_left_out_while_another_command_renders(folder, monkeypatch):
    test_transitions.two_shots(folder, monkeypatch, CUT)

    def busy(*_):
        raise Busy("A render is running.")

    pmag("render", "--draft")
    monkeypatch.setattr(sheets, "reel_frames", busy)
    assert light(folder) is None
