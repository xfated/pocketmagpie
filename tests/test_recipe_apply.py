import hashlib
import json
import shutil
from pathlib import Path

import pytest
from helpers import CLICKS, cut, fails, ffmpeg, make_trip, pmag
from test_recipes import edit_steps, edited, kept
from typer.testing import CliRunner

from pocketmagpie import edit, recipe_apply
from pocketmagpie.assemble import assemble_step, load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.effects import Use
from pocketmagpie.recipes import BoundPart, Recipe, recipes_folder
from pocketmagpie.scan import library, scan_step
from pocketmagpie.songs import keep
from pocketmagpie.sound import Placed
from pocketmagpie.sound.levels import Mix
from pocketmagpie.state import FolderSettings, UserError, open_folder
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


def make_new_trip(root):
    make_trip(root, 160)
    FolderSettings(presets=SMALL).save(open_folder(root).state / "folder.json")


@pytest.fixture(scope="module")
def new_trip(shared_template):
    return shared_template("recipe_apply_new", make_new_trip)


def new_folder(tmp_path, template):
    return open_folder(shutil.copytree(template, tmp_path / "Target"))


@pytest.fixture(scope="module")
def made(shared_template):
    def build(root):
        make_trip(root, 192)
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
            pmag("render")

    root = shared_template("recipe_apply", build)
    [video] = (root / ".pocketmagpie/workflows/first/output").glob("*.mp4")
    return root, str(video)


@pytest.fixture
def source(made, tmp_path):
    root = shutil.copytree(made[0], tmp_path / "Source")
    return open_folder(root), root / ".pocketmagpie/workflows/first/output" / made[
        1
    ].rsplit("/", 1)[1]


@pytest.fixture
def target(tmp_path, source, new_trip):
    other = new_folder(tmp_path, new_trip)
    make_tick()
    keep(CLICKS, None)
    return other


@pytest.fixture(scope="module")
def applied_trip(shared_template, made, tmp_path_factory):
    def build(root):
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            patch.setattr(
                "pocketmagpie.song.find_beats", lambda samples: ([0.5, 1, 1.5], [0.5])
            )
            recipe = recipes_folder(open_folder(made[0])) / f"{Path(made[1]).stem}.json"
            make_new_trip(root)
            make_tick()
            keep(CLICKS, None)
            pmag("recipe", "apply", recipe)

    return shared_template("recipe_apply_applied", build)


@pytest.fixture
def applied(applied_trip, source, tmp_path):
    other = open_folder(shutil.copytree(applied_trip, tmp_path / "Target"))
    make_tick()
    keep(CLICKS, None)
    return other


def recipe_path(source):
    folder, video = source
    return recipes_folder(folder) / f"{video.stem}.json"


def apply(source, *options):
    return pmag("recipe", "apply", recipe_path(source), *options)


def fingerprints(paths):
    return {
        str(path): (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
        for path in paths
        if path.is_file() and path.name != "activity.jsonl"
    }


def test_applying_a_recipe_to_new_footage_lays_what_carries_over_and_leaves_the_rest(
    source, target
):
    carried = Recipe.load(recipe_path(source)).cut()
    pmag("set", "song.delay=1")
    result = apply(source)
    head = load_revision(target)
    assert head.settings.song.delay == 0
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
    assert list((target.output).glob("*.mp4"))
    assert not (target.root / "Exports").exists()


def test_applying_a_recipe_leaves_the_originals_untouched(source, target):
    originals = fingerprints(target.root.glob("*.m*"))
    apply(source)
    assert fingerprints(target.root.glob("*.m*")) == originals


def add_clip(folder):
    ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=s=144x256:r=30:d=4", "-pix_fmt", "yuv420p",
        folder.root / "c.mp4",
    )  # fmt: skip


@pytest.mark.parametrize("options", [[], ["--dry-run"]])
def test_applying_a_recipe_twice_makes_no_new_revision(source, applied, options):
    target = applied
    revision = load_revision(target).revision
    again = apply(source, *options)
    assert load_revision(target).revision == revision
    assert set(again["steps"].values()) <= {"ready"}


def test_claude_reads_what_the_user_changed_before_it_applies_a_recipe(
    applied, monkeypatch
):
    [video] = applied.output.glob("*.mp4")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    pmag("build", "--outline")
    monkeypatch.setenv("PMAG_ACTOR", "you-ui")
    pmag("edit", "move", 1, "--to", 2)
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    add_clip(applied)

    said = fails("recipe", "apply", video.name)

    assert "The user changed the edit since you read it" in said
    assert "c.mp4" not in {file.path for file in library(applied).files}


def test_applying_again_after_new_clips_assembles_the_new_footage_again(
    source, applied
):
    target = applied
    add_clip(target)
    assert apply(source, "--dry-run")["steps"]["assemble"] == "would run"
    result = apply(source)
    assert result["steps"]["assemble"] == "ran"
    assert assemble_step(target).status(needs={}).status == "ready"
    assert "c.mp4" in {file.path for file in library(target).files}


def test_applying_to_a_folder_with_other_settings_reassembles(source, applied):
    pmag("set", "length=1.5")
    assert apply(source, "--dry-run")["steps"]["assemble"] == "would run"
    assert apply(source)["steps"]["assemble"] == "ran"


def test_a_second_refused_apply_does_not_offer_the_recipes_own_cut_as_before(
    source, target, monkeypatch
):
    def refuse(*args, **kwargs):
        raise UserError("Nope. Fix: do something")

    monkeypatch.setattr("pocketmagpie.edit.build", refuse)
    for _ in range(2):
        with pytest.raises(UserError, match="there was no cut before the recipe"):
            recipe_apply.apply_recipe(target, str(recipe_path(source)), False)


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
        "softs": {},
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


@pytest.mark.parametrize("setting", ["object", "around"])
def test_an_effect_tied_to_an_object_of_the_old_clip_is_dropped(setting):
    title = effect(0.2, 0.8)
    title = title.model_copy(
        update={"settings": title.settings | {setting: {"at": [0.5, 0.5]}}}
    )
    placed = recipe_apply.lay([(0.0, 2.0)], parts(effects=[title]), 2.0, FPS)
    assert placed.effects == []
    [lost] = placed.dropped
    assert lost.what == "effect 1 fade"
    assert lost.why.startswith("it used an object of the old clip")


def test_an_effect_that_ran_to_the_old_end_runs_to_the_new_end_even_when_it_ran_past_it():
    spans = [(0.0, 1.0), (1.0, 2.0)]
    placed = recipe_apply.lay(
        spans,
        parts(effects=[effect(1.0, 3.5), effect(3.2, 3.8), effect(0.0, 2.5)]),
        2.0,
        FPS,
    )
    assert [(use.from_, use.to) for use in placed.effects] == [(1.0, 2.0)]
    assert [(each.what, each.why) for each in placed.dropped] == [
        (
            "effect 2 fade",
            "it started after the end of the recipe's reel, where it was never seen",
        ),
        ("effect 3 fade", "the reel ends at 2.0 s"),
    ]


def test_a_transition_and_moves_stay_only_where_the_new_cut_and_clip_match():
    spans = [(0.0, 1.0), (1.0, 2.5), (2.5, 3.0)]
    first_cut, second_cut, mid_clip = 30, 75, 60
    dip = Then(transition="dip", length=0.2)
    move = {"move": "shake", "settings": {}}
    placed = recipe_apply.lay(
        spans,
        parts(
            thens={first_cut: dip, mid_clip: dip},
            moves={(first_cut, second_cut): [move], (0, first_cut): [move]},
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
    source, tmp_path, new_trip
):
    other = new_folder(tmp_path, new_trip)
    stamp = scan_step(other).stamp()
    result = CliRunner().invoke(app, ["recipe", "apply", str(recipe_path(source))])
    assert result.exit_code != 0
    assert "song is not in the song library" in result.stderr
    assert "Fix: " in result.stderr
    assert scan_step(other).stamp() == stamp
    assert not (other.artifacts / "edits").exists()


def test_a_dry_run_lists_steps_and_writes_nothing(source, target):
    before = fingerprints(target.root.rglob("*"))
    result = apply(source, "--dry-run")
    assert result["steps"]["assemble"] == "would run"
    assert fingerprints(target.root.rglob("*")) == before


def test_a_clip_taken_out_is_still_told_when_other_clips_were_changed():
    changed = recipe_apply.Instruction(
        number=1,
        step=2,
        command="edit remove",
        actor=None,
        rule="clip 2: s2 from 0.5 to 1 s, no reason given; clip 3 is taken out",
        taken_out=["Clip 3 is taken out."],
        original=[
            BoundPart.model_validate(
                {
                    "part": "clip",
                    "number": 2,
                    "shot": "s2",
                    "in": 0.5,
                    "out": 1.0,
                    "reel_from": 0.5,
                    "reel_to": 1.0,
                }
            )
        ],
    )
    assert "Clip 3 is taken out." in recipe_apply.instruction_line(changed)


def test_a_recipe_whose_length_is_not_on_a_frame_is_applied_once(source, target):
    path = recipe_path(source)
    recipe = json.loads(path.read_text())
    recipe["revision"]["settings"]["length"] = 2.05
    path.write_text(json.dumps(recipe))
    apply(source)
    revision = load_revision(target).revision
    again = apply(source)
    assert load_revision(target).revision == revision
    assert again["revision"] == revision
    assert set(again["steps"].values()) <= {"ready"}


def test_a_softness_goes_to_the_shot_with_the_same_time():
    softs = {(0, 30): 0.05, (30, 90): 0.02}
    placed = recipe_apply.lay([(0.0, 1.0), (1.0, 2.0)], parts(softs=softs), 2.0, 30)
    assert placed.softs == {0: 0.05}
    assert [(each.what, each.from_) for each in placed.dropped] == [("soft", 1.0)]
