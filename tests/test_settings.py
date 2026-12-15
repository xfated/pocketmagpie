import json

import pytest
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.outings import Outing, Outings, OutingSettings, outing_settings
from pocketmagpie.presets import vibes
from pocketmagpie.state import config, open_folder


@pytest.fixture
def outing():
    return Outing(id="day", label="", date="2027-03-04", files=[])


@pytest.fixture
def folder(tmp_path, outing):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    Outings(outings=[outing], ungrouped=[]).save(folder.state / "outings.json")
    return folder


def pmag_set(*args):
    return CliRunner().invoke(app, ["set", "day", *args])


def test_a_vibe_fills_the_settings_and_the_rest_stays_yours(
    folder, outing, tmp_path, monkeypatch
):
    pmag_set("length=20", "formats=square, feed_portrait", "look.strength=1")
    changes = ["pacing.high=3 beats", "vibe=calm"]
    preview = json.loads(pmag_set(*changes, "--dry-run", "--json").stdout)["settings"]
    assert outing_settings(folder, outing).vibe is None
    shown = pmag_set(*changes).stdout
    found = outing_settings(folder, outing)
    assert found.model_dump() == preview
    assert (found.length, found.formats) == (20, ["square", "feed_portrait"])
    assert found.pacing.model_dump() == {
        **vibes()["calm"]["pacing"],
        "high": "3 beats",
    }
    assert found.look.strength == vibes()["calm"]["look"]["strength"]
    assert "pacing.high = 3 beats" in shown
    assert "Vibes: calm, " in shown
    pmag_set("look.preset=null", "formats=null")
    found = outing_settings(folder, outing)
    assert (found.look.preset, found.formats) == (None, None)

    home = tmp_path / "home/.pocketmagpie/config.json"
    mine = {"mine": {"length": 9}, "calm": {"length": 8}}
    config().model_copy(update={"vibes": mine}).save(home)
    for name, length in {"mine": 9, "calm": 8}.items():
        pmag_set(f"vibe={name}")
        assert outing_settings(folder, outing).length == length


def test_every_built_in_vibe_is_valid():
    for name, settings in vibes().items():
        OutingSettings.model_validate({"vibe": name, **settings})


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("length", "has no value"),
        ("pacing.high=9 beats", "The setting pacing.high is wrong"),
        ("song.start=1 song=5", "The setting song"),
        ("formats=round", "round"),
        ("vibe=angry", "Choose from: calm"),
        ("vibe=", "Choose from: calm"),
        ("vibe.x=1", "Choose from: calm"),
        ("vibe=odd", "or the vibes in config.json"),
        ("vibe=round", "no format 'round'"),
    ],
)
def test_wrong_settings_are_explained_and_not_saved(
    folder, outing, change, message, tmp_path
):
    odd = {"odd": {"colour": "red"}, "round": {"formats": ["round"]}}
    home = tmp_path / "home/.pocketmagpie/config.json"
    config().model_copy(update={"vibes": odd}).save(home)
    result = pmag_set(*(change.split() if change.startswith("song") else [change]))
    assert (result.exit_code, message in result.stderr) == (1, True), result.stderr
    assert outing_settings(folder, outing) == OutingSettings()
