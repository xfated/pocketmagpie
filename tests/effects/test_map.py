import json

import cv2
import map_data
import numpy as np
import pytest
from contracts.checks import FPS, effect_canvas, run_effect
from helpers import build_two_shots, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import effects, maps
from pocketmagpie.cli import app
from pocketmagpie.effects.base import covered_frames
from pocketmagpie.state import open_folder

BANFF = "Banff, Alberta, Canada"
JASPER = "Jasper, Alberta, Canada"
PLAIN = {"show": [BANFF, JASPER], "border": "none", "closest": 300}
RED, GREEN = [255, 0, 0], [0, 255, 0]
FILLED = PLAIN | {"water": "#00ff00", "land": "#00ff00"}


@pytest.fixture(autouse=True)
def world(monkeypatch):
    map_data.install(monkeypatch)


def played(cache, settings):
    on = effect_canvas(cache)
    tool = effects.EFFECTS["map"]
    valid = dict(tool.settings.model_validate(settings))
    return run_effect(tool.make(on, **valid)), list(covered_frames(on))


def near(frame, colour, within=3):
    return (np.abs(frame - colour).max(axis=2) <= within).mean()


def test_a_map_covers_the_shot_only_for_its_time(tmp_path):
    frames, covered = played(tmp_path, FILLED)
    assert near(frames[covered[0]], GREEN) == 1
    assert near(frames[covered[0] - 1], GREEN) < 0.1


def test_clear_water_and_land_leave_the_shot(tmp_path):
    frames, covered = played(tmp_path, PLAIN | {"water": "none", "land": "none"})
    assert np.abs(frames[covered[0]] - run_effect("null")[covered[0]]).max() <= 3


def test_a_highlight_takes_keys(tmp_path):
    keys = [{"at": covered / FPS, "value": v} for covered, v in ((10, 0), (19, 1))]
    highlight = {"region": "Alberta", "colour": "#ff0000", "opacity": keys}
    frames, covered = played(tmp_path, FILLED | {"highlight": [highlight]})
    assert near(frames[covered[0]], GREEN) == 1
    assert near(frames[covered[-1]], RED) > 0.5


def test_a_pin_pops_on_at_its_time(tmp_path):
    pin = {"place": BANFF, "from": 15 / FPS, "colour": "#ff0000", "size": 0.1}
    frames, _ = played(tmp_path, FILLED | {"pins": [pin]})
    assert near(frames[14], GREEN) == 1
    assert near(frames[15], RED) > 0.002


def test_a_route_draws_on(tmp_path):
    route = {
        "through": [BANFF, JASPER],
        "colour": "#ff0000",
        "line": 0.05,
        "draw_to": [{"at": 10 / FPS, "value": 0}, {"at": 19 / FPS, "value": 1}],
    }
    frames, _ = played(tmp_path, FILLED | {"routes": [route]})
    shares = [near(frames[n], RED, within=60) for n in (10, 14, 19)]
    assert shares[0] == 0 < shares[1] < shares[2]


def test_a_still_view_draws_the_ground_once(tmp_path, monkeypatch):
    from pocketmagpie.layers import map as drawn

    calls = []
    ground = drawn.ground_picture
    monkeypatch.setattr(
        drawn, "ground_picture", lambda *a: calls.append(1) or ground(*a)
    )
    route = {
        "through": [BANFF, JASPER],
        "draw_to": [{"at": 10 / FPS, "value": 0}, {"at": 19 / FPS, "value": 1}],
    }
    played(tmp_path, PLAIN | {"routes": [route]})
    assert len(calls) == 1


@pytest.fixture
def trip(tmp_path, monkeypatch):
    made = tmp_path / "Trip"
    made.mkdir()
    make_trip(made, 192)
    folder = open_folder(made)

    def build(settings):
        effect = {"effect": "map", "from": 0, "to": 1, "settings": settings}
        flat = {"effect": "flat", "from": 0, "to": 1, "settings": {}}
        build_two_shots(folder, monkeypatch, effects=[flat, effect])
        return folder

    return build


WIDE, HIGH = 270, 480


def drawn_on_black(cache, settings):
    on = effects.Canvas(WIDE, HIGH, FPS, 0, 1, cache, 0, FPS, "effect")
    tool = effects.EFFECTS["map"]
    chain = tool.make(on, **dict(tool.settings.model_validate(settings)))
    still = cache / f"{len(list(cache.glob('*.png')))}.png"
    source = f"color=black:s={WIDE}x{HIGH}:r={FPS}:d=1,format=gbrp,{chain}"
    ffmpeg("-filter_complex", source, "-frames:v", "1", still)
    return cv2.imread(str(still)).astype(int)[..., ::-1]


def red_middle(frame):
    rows, columns = np.nonzero(np.abs(frame - RED).max(axis=2) <= 60)
    return (columns.mean() + 0.5) / WIDE, (rows.mean() + 0.5) / HIGH


def test_positions_are_where_the_pins_and_route_ends_are_drawn(trip, tmp_path):
    route = {"through": [BANFF, JASPER], "bend": 0.4, "colour": "#ff0000"}
    settings = PLAIN | {"routes": [route], "pins": [{"place": BANFF}]}
    trip(settings)
    answer = pmag("maps", "positions", 2)
    [(_, placed)] = answer["formats"].items()
    at = {each["place"]: (each["x"], each["y"]) for each in placed}
    assert set(at) == {BANFF, JASPER} and answer["from"] == 0
    black = FILLED | {"water": "black", "land": "black"}
    for place in (BANFF, JASPER):
        pin = {"place": place, "colour": "#ff0000", "size": 0.04}
        frame = drawn_on_black(tmp_path, black | {"pins": [pin]})
        assert red_middle(frame) == pytest.approx(at[place], abs=0.005)
    end = {"end": "dot", "head": 6, "line": 0.005, "draw_from": 0.999}
    frame = drawn_on_black(tmp_path, black | {"routes": [route | end]})
    assert red_middle(frame) == pytest.approx(at[JASPER], abs=0.01)


def banff_of(answer):
    [placed] = answer["formats"].values()
    return next(each for each in placed if each["place"] == BANFF)


def test_positions_of_a_moving_view_are_keys(trip):
    views = [{"at": 0, "show": ["Canada"]}, {"at": 0.9, "show": [BANFF]}]
    trip({"views": views})
    placed = banff_of(pmag("maps", "positions", 2))
    keys = placed["x"]
    assert 2 < len(keys) < 30 and keys[0]["at"] == 0 and "ease" not in keys[0]
    assert placed["y"][-1]["value"] == pytest.approx(0.5, abs=0.01)


def test_positions_of_stepped_motion_hold(trip):
    views = [{"at": 0, "show": ["Canada"]}, {"at": 0.9, "show": [BANFF]}]
    trip({"views": views, "motion_fps": 5})
    placed = banff_of(pmag("maps", "positions", 2))
    assert {key["ease"] for key in placed["x"]} == {"hold"} and len(placed["x"]) <= 6


def test_positions_needs_a_map(trip):
    trip(PLAIN)
    result = CliRunner().invoke(app, ["maps", "positions", "1", "--json"])
    assert result.exit_code != 0 and "a map effect: 2" in " ".join(
        result.stderr.split()
    )


def test_the_sample_needs_no_data():
    maps.data_path().unlink()
    result = CliRunner().invoke(app, ["sample", "map", "--json"])
    assert result.exit_code == 0, result.stderr
    assert json.loads(result.stdout)["file"].endswith(".mp4")
