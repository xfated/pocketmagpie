import fcntl
import json

import pytest
from typer.testing import CliRunner

from pocketmagpie import state
from pocketmagpie.cli import app
from pocketmagpie.outings import Outing, Outings, OutingSettings, outing_settings
from pocketmagpie.presets import presets, save_vibe, vibes
from pocketmagpie.state import (
    Busy,
    FolderSettings,
    config,
    folder_settings,
    open_folder,
)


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


def test_an_outing_can_be_saved_as_a_vibe(folder, outing, tmp_path, monkeypatch):
    home = tmp_path / "home/.pocketmagpie"
    config().model_copy(update={"vibes": {"odd": {"colour": "red"}}}).save(
        home / "config.json"
    )
    before = (home / "config.json").read_bytes()
    pmag_set("length=20", "vibe=calm", "pacing.high=3 beats")
    saved = CliRunner().invoke(app, ["save-vibe", "day", "mine", "--json"])
    assert "mine" in json.loads(saved.stdout)["vibes"]
    assert (home / "config.bak.json").read_bytes() == before
    calm = vibes()["calm"]
    mine = calm | {"pacing": calm["pacing"] | {"high": "3 beats"}}
    assert vibes()["mine"] == mine  # Not the length, which vibes leave alone.
    assert config().active_folder == folder.root
    refused = CliRunner().invoke(app, ["save-vibe", "day", "My vibe"])
    assert (refused.exit_code, "a-z, 0-9 and _" in refused.stderr) == (1, True)

    # Neither may save what it read before the other was done.
    monkeypatch.setattr(state, "PATIENCE", 0)
    with open(home / "config.lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(Busy):
            open_folder(folder.root)
        with pytest.raises(Busy):
            save_vibe("other", OutingSettings().model_dump())


def set_folder(*args):
    return CliRunner().invoke(app, ["set-folder", *args])


def test_folder_settings_are_checked_and_backed_up(folder):
    path = folder.state / "folder.json"
    square = "presets.formats.square.long_edge"
    formats = "presets.defaults.formats=square,feed_portrait"
    preview = set_folder("clock_offsets.dji=-1.5", formats, "--dry-run")
    assert "clock_offsets.dji = -1.5" in preview.stdout
    assert not path.exists()
    set_folder("clock_offsets.dji=-1.5", formats)
    first = path.read_bytes()
    shown = json.loads(set_folder(f"{square}=720", "--json").stdout)
    assert shown["presets"]["formats"]["square"]["long_edge"] == 720
    assert (folder.state / "folder.bak.json").read_bytes() == first
    changed = {"formats": {"square": {"long_edge": 720}}}
    changed["defaults"] = {"formats": ["square", "feed_portrait"]}
    both = FolderSettings(clock_offsets={"dji": -1.5}, presets=changed)
    assert folder_settings(folder) == both
    set_folder(f"{square}=720")  # Nothing new, so the backup stays.
    assert (folder.state / "folder.bak.json").read_bytes() == first

    for change, message in {
        f"{square}=9999999": "formats.square.long_edge is wrong",
        "clock_offsets.dji=late": "The setting clock_offsets.dji is wrong",
        "clock_offsets.dji=1e9": "The setting clock_offsets.dji is wrong",
        "presets.defaults.formats=typo": "There is no format 'typo'",
        "colour=red": "The setting colour is wrong",
        "colour_profiles.dji=../looks/x": "The setting colour_profiles.dji is wrong",
        "colour_profiles.dji=a,b": "The setting colour_profiles.dji is wrong",
    }.items():
        refused = set_folder("clock_offsets.gopro=2", change)
        assert (refused.exit_code, message in refused.stderr) == (1, True)
        assert folder_settings(folder) == both
    assert "long_edge = 720" in set_folder().stdout
    set_folder(f"{square}=null", "clock_offsets.dji=null")
    assert presets(folder).formats["square"].long_edge == 1080
    assert folder_settings(folder).clock_offsets == {}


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
