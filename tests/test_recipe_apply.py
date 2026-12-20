import hashlib
import shutil

import pytest
from helpers import CLICKS, cut, make_trip, pmag
from test_recipes import edit_steps, edited, kept
from typer.testing import CliRunner

from pocketmagpie import edit, recipe_apply
from pocketmagpie.assemble import load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.effects import Use
from pocketmagpie.recipes import Recipe, recipes_folder
from pocketmagpie.scan import scan_step
from pocketmagpie.songs import keep
from pocketmagpie.sound import Placed
from pocketmagpie.sound.levels import Mix
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.transitions import Then

SMALL = {
    "draft": {"long_edge": 512},
    "formats": {"reels_vertical": {"long_edge": 256, "max_upscale": 1.58}},
}
FPS = 30
FADE = {"way": "out", "colour": "black", "ease": "linear", "amount": 1.0}


def make_tick():
    pmag("sounds", "make", "tick", "--name", "tick")


@pytest.fixture(autouse=True)
def draft_encoder(monkeypatch):
    monkeypatch.setattr("pocketmagpie.presets.HARDWARE", False)
    monkeypatch.setattr(
        "pocketmagpie.song.find_beats", lambda samples: ([0.5, 1, 1.5], [0.5])
    )


def new_folder(tmp_path, name):
    root = tmp_path / name
    root.mkdir()
    folder = open_folder(make_trip(root, 160))
    FolderSettings(presets=SMALL).save(folder.state / "folder.json")
    return folder


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    root = make_trip(tmp_path_factory.mktemp("Trip"), 192)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        patch.setattr(
            "pocketmagpie.song.find_beats", lambda samples: ([0.5, 1, 1.5], [0.5])
        )
        folder = open_folder(root)
        FolderSettings(presets=SMALL).save(folder.state / "folder.json")
        cut(folder, {"look": {"preset": None}, "length": 2.1})
        pmag("proxies")
        pmag("song", CLICKS)
        make_tick()
        laid = load_revision(folder)
        laid.effects = [effect(0, 0.3), effect(1.5, 2.1)]
        laid.sounds = [Placed(sound="tick", at=0.5)]
        laid.mix = Mix(song_volume=-3)
        laid.clips[0].then = Then(transition="mix", length=0.2)
        laid.save(revision_path(folder, laid))
        [video] = pmag("render")["files"]
    return root, video


@pytest.fixture
def source(made, tmp_path):
    root = shutil.copytree(made[0], tmp_path / "Source")
    return open_folder(root), root / ".pocketmagpie/renders" / made[1].rsplit("/", 1)[1]


@pytest.fixture
def target(tmp_path, source):
    other = new_folder(tmp_path, "Target")
    make_tick()
    keep(CLICKS, None)
    return other


def recipe_path(source):
    folder, video = source
    return recipes_folder(folder) / f"{video.stem}.json"


def apply(source, *options):
    return pmag("recipe", "apply", recipe_path(source), *options)


def fingerprints(folder):
    return sorted(
        (str(path), path.stat().st_mtime_ns)
        for path in folder.root.rglob("*")
        if path.is_file() and path.name != "activity.jsonl"
    )


def originals_of(folder):
    return {
        path.name: (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in folder.root.glob("*.m*")
    }


def test_applying_a_recipe_to_new_footage_lays_what_carries_over_and_leaves_the_rest(
    source, target
):
    carried = Recipe.load(recipe_path(source)).cut()
    originals = originals_of(target)
    result = apply(source)
    head = load_revision(target)
    assert head.command == f"recipe apply {source[1].name}"
    assert head.actor
    assert result["steps"] == {
        "scan": "ready",
        "proxies": "ran",
        "song": "ran",
        "analyse": "ran",
        "assemble": "ran",
        "draft": "ran",
    }
    assert (head.effects, head.sounds, head.mix) == (
        carried.effects,
        carried.sounds,
        carried.mix,
    )
    assert head.settings.length == carried.settings.length
    assert result["laid"] == {
        "effects": 2,
        "sounds": 1,
        "mix": True,
        "transitions": 1,
        "moves": 0,
    }
    assert result["warnings"] == []
    assert list((target.state / "renders").glob("*.mp4"))
    assert not (target.root / "Exports").exists()
    assert originals_of(target) == originals
    apply(source)
    assert load_revision(target).revision == head.revision


def effect(start, end):
    return Use(effect="fade", **{"from": start}, to=end, settings=FADE)


def parts(**changes):
    found = {
        "length": 3.0,
        "effects": [],
        "sounds": [],
        "mix": Mix(),
        "thens": {},
        "moves": {},
    }
    return edit.ReelParts(**(found | changes))


def test_laying_on_a_shorter_reel_drops_what_starts_past_the_end_and_keeps_the_end():
    spans = [(0.0, 1.0), (1.0, 2.0)]
    tick = Placed(sound="tick", at=2.5)
    placed = recipe_apply.lay(
        spans,
        parts(
            effects=[
                effect(0.5, 1.5),
                effect(2.2, 2.8),
                effect(1.0, 3.0),
                effect(0.2, 2.5),
            ],
            sounds=[tick, tick.model_copy(update={"at": 1.0})],
        ),
        2.0,
        FPS,
    )
    assert [(use.from_, use.to) for use in placed.effects] == [(0.5, 1.5), (1.0, 2.0)]
    assert [use.at for use in placed.sounds] == [1.0]
    assert [(each.what, each.why) for each in placed.dropped] == [
        ("effect 2 fade", "the reel ends at 2.0 s"),
        ("effect 4 fade", "the reel ends at 2.0 s"),
        ("sound 1 tick", "the reel ends at 2.0 s"),
    ]


def test_a_transition_and_moves_stay_only_where_the_new_cut_and_clip_match():
    spans = [(0.0, 1.0), (1.0, 2.5), (2.5, 3.0)]
    dip = Then(transition="dip", length=0.2)
    move = {"move": "shake", "settings": {}}
    placed = recipe_apply.lay(
        spans,
        parts(
            thens={30: dip, 60: dip},
            moves={(30, 75): [move], (0, 30): [move]},
        ),
        3.0,
        FPS,
    )
    assert placed.thens == {0: dip}
    assert placed.moves == {1: [move], 0: [move]}
    assert [each.what for each in placed.dropped] == ["dip transition"]


def test_a_step_that_changed_a_clip_becomes_an_instruction_and_a_pace_change_does_not(
    source,
):
    folder, _ = source
    trimmed = edited(folder, "edit trim", **{"1": 1.0})
    recipe = kept(folder, source[1]).model_copy(
        update={"steps": edit_steps(folder, trimmed)}
    )
    [instruction] = recipe_apply.instructions_of(recipe)
    assert (instruction.number, instruction.command) == (1, "edit trim")
    assert instruction.rule.startswith("clip 2: s2 from 0.5 to 1 s")
    [original] = instruction.original
    assert (original.part, original.number, original.shot) == ("clip", 2, "s2")
    assert (original.in_, original.out, original.reel_from) == (0.5, 1.0, 0.5)
    assert recipe_apply.instruction_line(instruction).startswith("1. Re-pick clip 2 (")
    paced = edited(folder, "edit pace", **{"0": 1.4})
    paced.settings.pacing.max_seconds = 3.0
    paced.save(revision_path(folder, paced))
    assert edit_steps(folder, paced)[-1].carries_over


def test_a_song_that_is_not_in_the_library_is_refused_before_anything_runs(
    source, tmp_path
):
    other = new_folder(tmp_path, "Target")
    stamp = scan_step(other).stamp()
    result = CliRunner().invoke(app, ["recipe", "apply", str(recipe_path(source))])
    assert result.exit_code != 0
    assert "song is not in the song library" in result.stderr
    assert "Fix: " in result.stderr
    assert scan_step(other).stamp() == stamp
    assert not (other.state / "project/edits").exists()


def test_a_dry_run_lists_steps_and_instructions_and_writes_nothing(source, target):
    before = fingerprints(target)
    result = apply(source, "--dry-run")
    assert result["steps"]["proxies"] == "would run"
    assert result["revision"] is None
    assert fingerprints(target) == before
