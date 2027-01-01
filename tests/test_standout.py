import json
import platform
import sys
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import cli, localmodel, machine, sam, standout, subjects
from pocketmagpie.cutouts import Of, load_saved
from pocketmagpie.engines import standout_onnx
from pocketmagpie.state import HealthSettings, open_folder
from scripts import doctor
from tests.test_cutouts import (
    cache_in,
    disc_and_corner,
    disc_clip,
    finder_finds,
    made_cut_outs,
    pmag,
    searched_every_frame,
)


@pytest.fixture(autouse=True)
def a_big_linux_computer(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(machine, "memory_gb", lambda: 32.0)


def choose(setting):
    path = Path.home() / ".pocketmagpie/config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"models": setting}))


def install():
    standout.model_path().parent.mkdir(parents=True, exist_ok=True)
    standout.model_path().touch()


@pytest.mark.parametrize(
    ("system", "memory", "setting", "strong"),
    [
        ("linux", 15.7, "auto", True),
        ("linux", 7.7, "auto", False),
        ("linux", 32.0, "light", False),
        ("linux", 7.7, "strong", True),
        ("darwin", 64.0, "strong", False),
    ],
)
def test_the_memory_and_the_setting_choose_the_models(
    monkeypatch, system, memory, setting, strong
):
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(machine, "memory_gb", lambda: memory)
    choose(setting)
    assert machine.strong_models() is strong


def stand_out(monkeypatch, found):
    asked = []

    def find_seed(frames, seed, scratch, limits):
        asked.append("stand-out")
        return found

    def follow_seed(frames, count, seed, detail, scratch, limits):
        asked.append(f"follow {count} {detail}")
        pictures = np.load(frames, mmap_mode="r")
        disc = [np.packbits(pictures[n][..., 0] > 200) for n in range(count - 1)]
        return [*disc, None]

    monkeypatch.setattr(standout, "find_seed", find_seed)
    monkeypatch.setattr(sam, "follow_seed", follow_seed)
    return asked


def cut_things(folder, monkeypatch, *arguments, found=True):
    disc_clip(folder)
    finder = finder_finds(monkeypatch, disc_and_corner)
    asked = stand_out(monkeypatch, found)
    result = pmag("cutouts", "c001", "--end", 0.5, *arguments, "--json")
    assert result.exit_code == 0, result.stderr
    return asked, finder, json.loads(result.stdout)


@pytest.fixture
def trip(tmp_path):
    (tmp_path / "Trip").mkdir()
    open_folder(tmp_path / "Trip")
    return tmp_path / "Trip"


def test_a_thing_with_no_point_is_what_stands_out_followed_by_sam(trip, monkeypatch):
    install()
    asked, finder, report = cut_things(trip, monkeypatch, "--of", "things")
    assert asked == ["stand-out", "follow 5 fast"]
    assert finder == []
    saved = load_saved(trip / report["path"])
    assert saved.matte(0).any()
    assert not saved.matte(4).any()
    assert report["filled"] == 0
    assert made_cut_outs() == [
        {
            "of": "things",
            "found_by": "stand_out",
            "model": "small",
            "start": 0,
            "frames": 5,
        }
    ]


@pytest.mark.parametrize(
    ("arguments", "setting", "installed"),
    [
        (["--of", "people"], "auto", True),
        (["--of", "things"], "light", True),
        (["--of", "things"], "auto", False),
        (["--of", "things", "--at", "0.02,0.02"], "vision", True),
    ],
)
def test_the_finder_still_cuts_everything_else(
    trip, monkeypatch, arguments, setting, installed
):
    if installed:
        install()
    if setting == "vision":
        pmag("set-folder", "cutouts.engine=vision")
    else:
        choose(setting)
    asked, finder, _ = cut_things(trip, monkeypatch, *arguments)
    assert (asked, finder) == ([], [5])


def test_when_nothing_stands_out_the_finder_is_asked(trip, monkeypatch):
    install()
    asked, finder, _ = cut_things(trip, monkeypatch, "--of", "things", found=False)
    assert (asked, finder) == (["stand-out"], [5])
    assert made_cut_outs() == [searched_every_frame("nothing_stands_out", "things")]


def test_what_stands_out_is_saved_apart_and_a_mac_never_reads_it(tmp_path, monkeypatch):
    where, _ = cache_in(tmp_path)
    finder, person = where(), where(of=Of.people)
    install()
    own = where()
    assert own != finder
    assert where(of=Of.people) == person
    monkeypatch.setattr(sys, "platform", "darwin")
    assert where() not in (own, finder)


@pytest.mark.parametrize(
    ("setting", "fetched", "reason"),
    [
        ("auto", ["finder", "stand-out"], "32 GB of memory"),
        ("light", ["finder"], '"models" is "light"'),
    ],
)
def test_fetching_says_which_models_were_chosen_and_why(
    monkeypatch, setting, fetched, reason
):
    choose(setting)
    got = []
    monkeypatch.setattr(subjects, "fetch_model", lambda: got.append("finder"))
    monkeypatch.setattr(standout, "fetch_model", lambda: got.append("stand-out"))
    result = CliRunner().invoke(cli.app, ["models", "fetch", "subjects"])
    assert result.exit_code == 0, result.stderr
    assert got == fetched
    assert reason in result.stdout
    assert "config.json" in result.stdout


def test_the_model_is_downloaded_at_the_pinned_revision_and_checked(monkeypatch):
    got = []
    monkeypatch.setattr(localmodel, "keep_pinned", lambda *args, **_: got.append(args))
    standout.fetch_model()
    [(url, target, sha256, _)] = got
    assert "/534d3c82d3bb8b2f0867db6dfbc3a525b8e42f67/onnx/model.onnx" in url
    assert target == standout.model_path()
    assert sha256.startswith("58f621f0")


@pytest.mark.parametrize(
    ("setting", "installed", "told"),
    [("strong", False, True), ("light", False, False), ("strong", True, False)],
)
def test_doctor_names_the_stand_out_model_only_when_it_is_wanted_and_missing(
    monkeypatch, setting, installed, told
):
    monkeypatch.setattr(platform, "system", lambda: "Linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    choose(setting)
    if installed:
        install()
    assert any("stand-out" in line for line in doctor.optional_notes()) is told


def test_the_model_runs_apart_under_the_lock_and_the_memory_guard(
    tmp_path, monkeypatch
):
    seen = {}

    def run(command, **options):
        seen.update(command=command, **options)
        seen["asked"] = json.loads(Path(command[-2]).read_text())
        np.save(command[-1], np.ones((2, 2), bool))

    monkeypatch.setattr(localmodel.health, "critical_guard", lambda _: "guard")
    found = standout.find_seed(
        tmp_path / "f.npy", tmp_path / "seed.npy", tmp_path, HealthSettings(), run
    )
    assert found
    assert seen["command"][:2] == [Path(sys.executable), standout.ENGINE]
    assert seen["guard"] == "guard"
    assert "online" not in seen
    assert seen["asked"]["model"] == str(standout.model_path())


def test_the_seed_is_the_largest_part_that_stands_out():
    chance = np.zeros((8, 8), np.float32)
    chance[0, 0] = 0.9
    chance[3:7, 3:7] = 0.8
    chance[0, 5:] = 0.4
    seed = standout_onnx.largest_part(chance, (16, 16))
    assert seed[8:12, 8:12].all()
    assert not seed[:4].any()
    assert not standout_onnx.largest_part(chance * 0.5, (16, 16)).any()
