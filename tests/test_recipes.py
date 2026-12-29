import hashlib
import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import CLICKS, cut, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import recipes, transitions
from pocketmagpie.assemble import Edit, Head, load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.collage import Collage
from pocketmagpie.insets import Inset, InsetBox
from pocketmagpie.presets import FORMATS_NEWER_THAN_SAVED_DRAFTS
from pocketmagpie.recipes import Known, Recipe, recipes_folder
from pocketmagpie.song import song_path
from pocketmagpie.state import FolderSettings, UserError, open_folder

REEL = {"long_edge": 256, "max_upscale": 1.58}
SMALL = {"draft": {"long_edge": 512}, "formats": {"reels_vertical": REEL}}
FORMAT = "reels_vertical"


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
            cut(folder, {"look": {"preset": None}})
            pmag("proxies")
            pmag("song", CLICKS)
            pmag("render")

    root = shared_template("recipes", build)
    [video] = (root / ".pocketmagpie/workflows/first/output").glob("*.mp4")
    return root, str(video)


@pytest.fixture
def folder(made, tmp_path):
    return open_folder(shutil.copytree(made[0], tmp_path / made[0].name))


@pytest.fixture
def video(made, folder):
    return folder.output / made[1].rsplit("/", 1)[1]


def kept(folder, video):
    return Recipe.load(recipes_folder(folder) / f"{video.stem}.json")


def test_a_draft_render_writes_a_recipe_of_the_video_its_inputs_and_the_cut(
    folder, video
):
    recipe = kept(folder, video)
    cut = load_revision(folder)
    assert (
        recipe.video.sha256
        == "sha256:" + hashlib.sha256(video.read_bytes()).hexdigest()
    )
    assert (recipe.video.format, recipe.video.final) == (FORMAT, False)
    originals = {each.path for each in recipe.inputs if each.role == "original"}
    assert originals == {"a.mp4", "b.mov"}
    assert {each.role for each in recipe.inputs} == {"original", "proxy", "song"}
    assert all(each.sha256.startswith("sha256:") for each in recipe.inputs)
    assert recipe.revision == json.loads(cut.model_dump_json(by_alias=True))
    assert recipe.presets["draft"]["long_edge"] == 512
    assert recipe.render_fingerprints["revision"]
    assert recipe.environment.ffmpeg not in ("", "missing")


def test_a_recipe_records_a_newer_format_only_when_its_video_uses_it(folder, video):
    newer = set(FORMATS_NEWER_THAN_SAVED_DRAFTS)
    assert not newer & set(kept(folder, video).presets["formats"])
    pmag("set", "formats=landscape_3x2")
    [made] = pmag("render", "--draft")["files"]
    recorded = kept(folder, Path(made)).presets["formats"]
    assert newer & set(recorded) == {"landscape_3x2"}
    assert recipes.preset_differences(folder, kept(folder, Path(made))) == []


def test_recipe_show_and_list_name_the_video(folder, video):
    recipe = kept(folder, video)
    shown = pmag("recipe", "show", video.name)
    assert shown["video"]["sha256"] == recipe.video.sha256
    assert [step["name"] for step in shown["steps"]][-1] == "render"
    assert pmag("recipe", "list")["recipes"][0]["name"] == video.name


def test_a_moved_video_is_found_by_its_hash(folder, video):
    moved = folder.root / "Elsewhere.mp4"
    shutil.move(video, moved)
    assert pmag("recipe", "show", moved)["video"]["name"] == video.name


def test_a_draft_render_succeeds_with_an_original_moved_away(folder, video):
    (recipes_folder(folder) / f"{video.stem}.json").unlink()
    shutil.move(folder.root / "a.mp4", folder.root.parent / "a.mp4")
    result = CliRunner().invoke(app, ["render", "--json"])
    assert result.exit_code == 0
    found = {each.path: each.sha256 for each in kept(folder, video).inputs}
    assert found["a.mp4"] == "missing"


@pytest.mark.parametrize("error", [UserError("no room"), RuntimeError("no room")])
def test_a_recipe_that_cannot_be_written_is_a_warning_not_a_failure(
    folder, video, monkeypatch, error
):
    def refuse(*args):
        raise error

    (recipes_folder(folder) / f"{video.stem}.json").unlink()
    monkeypatch.setattr("pocketmagpie.recipes.write", refuse)
    result = CliRunner().invoke(app, ["render", "--json"])
    assert result.exit_code == 0
    assert "The recipe of" in result.stdout and "no room" in result.stdout


def test_a_malformed_hash_cache_entry_does_not_fail_a_render(folder, video):
    cache = folder.state / "cache/hashes.json"
    entries = json.loads(cache.read_text())
    cache.write_text(json.dumps({key: each[:2] for key, each in entries.items()}))
    (recipes_folder(folder) / f"{video.stem}.json").unlink()
    result = CliRunner().invoke(app, ["render", "--json"])
    assert result.exit_code == 0
    assert kept(folder, video).video.name == video.name


def edited(folder, command, **changes):
    first = load_revision(folder)
    cut = first.model_copy(deep=True)
    cut.revision, cut.parent, cut.command = first.revision + 1, first.revision, command
    for index, out in changes.items():
        cut.clips[int(index)].out = out
    cut.save(revision_path(folder, cut))
    Head(alternative="a", revision=cut.revision).save(
        folder.artifacts / "edits/head.json"
    )
    return cut


def edit_steps(folder, cut):
    return recipes._edit_steps(folder, cut, 1)


def test_an_edit_that_changes_a_clip_is_bound_to_the_footage(folder):
    changed = edited(folder, "edit trim", **{"1": 1.0})
    older, newer = edit_steps(folder, changed)
    assert (older.carries_over, older.rule) == (True, None)
    assert not newer.carries_over
    assert newer.rule and newer.rule.startswith("clip 2: s2 from 0.5 to 1 s")


def test_a_first_revision_that_is_not_an_assemble_is_bound_to_every_clip(folder):
    first = load_revision(folder)
    first.clips[0].why = "the best view"
    first.command = "build"
    first.save(revision_path(folder, first))
    [step] = edit_steps(folder, first)
    assert not step.carries_over
    assert "clip 1: s1 from 1 to 1.5 s, the best view" in step.rule
    assert "clip 2: s2 from 0.5 to 1.25 s, no reason given" in step.rule
    assert step.rule.count("clip") == len(first.clips)


def test_a_later_assemble_carries_over_even_when_the_clips_change(folder):
    changed = edited(folder, "assemble", **{"0": 1.4})
    assert all(step.carries_over for step in edit_steps(folder, changed))


def test_an_edit_step_knows_who_made_the_edit_and_when(folder):
    cut = load_revision(folder)
    at = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    Edit(alternative="a", revision=1, at=at, actor="user", command="assemble").append(
        folder.artifacts / "history.jsonl"
    )
    [step] = edit_steps(folder, cut)
    assert step.at == at


def test_the_revisions_that_are_gone_are_left_out_of_the_steps(folder):
    changed = edited(folder, "edit trim")
    revision_path(folder, Head(alternative="a", revision=1)).unlink()
    assert len(edit_steps(folder, changed)) == 1


def test_a_clip_that_is_taken_out_is_named(folder):
    changed = edited(folder, "edit cut")
    changed.clips.pop()
    changed.save(revision_path(folder, changed))
    [_, newer] = edit_steps(folder, changed)
    assert newer.rule == "clip 3 is taken out"


def inset_of(shot, out):
    return Inset(
        shot=shot,
        file="f",
        **{"in": 0, "from": 0},
        out=out,
        to=out,
        box=InsetBox(width=0.5, height=0.5),
    )


def test_an_inset_that_is_new_changed_or_taken_out_is_named(folder):
    first = load_revision(folder)
    first.insets = [inset_of("i1", 1), inset_of("i2", 2)]
    first.save(revision_path(folder, first))
    changed = edited(folder, "edit inset")
    changed.insets = first.insets
    changed.save(revision_path(folder, changed))
    [_, newer] = edit_steps(folder, changed)
    assert newer.carries_over
    changed.insets = [inset_of("i1", 1), inset_of("i2", 3), inset_of("i3", 1)]
    changed.save(revision_path(folder, changed))
    [_, newer] = edit_steps(folder, changed)
    assert newer.rule == "inset 2: i2 from 0 to 3 s; inset 3: i3 from 0 to 1 s"
    changed.insets = changed.insets[:1]
    changed.save(revision_path(folder, changed))
    [_, newer] = edit_steps(folder, changed)
    assert newer.rule == "inset 2 is taken out"


def test_a_collage_cell_that_changed_is_named(folder):
    cell = {
        "shot": "s9",
        "file": "x",
        "in": 0,
        "out": 1,
        "column": 0,
        "row": 0,
        "lands": 0,
    }
    grid = {"from": 0, "to": 1, "columns": 1, "rows": 1, "cells": [cell]}
    changed = edited(folder, "edit collage")
    changed.collages = [Collage.model_validate(grid)]
    changed.save(revision_path(folder, changed))
    [_, newer] = edit_steps(folder, changed)
    assert newer.rule == "collage cell 1: s9 from 0 to 1 s"


def test_the_steps_say_what_ran_when_and_how(folder, video):
    first = load_revision(folder)
    first.actor = "user"
    first.save(revision_path(folder, first))
    recipe = recipes.write(folder, first, FORMAT, video, False, {})
    by_name = {step.name: step for step in recipe.steps}
    assert all(step.carries_over for step in recipe.steps)
    assert all(step.at for step in recipe.steps if step.name != "edit")
    assert [step.number for step in recipe.steps] == list(
        range(1, len(recipe.steps) + 1)
    )
    assert by_name["scan"].command == "pmag scan"
    assert by_name["scan"].details["stamp inputs"].startswith("b2:")
    assert set(by_name["proxies"].details) == {
        "stamp inputs",
        "options for a.mp4",
        "options for b.mov",
    }
    assert by_name["render"].command == "pmag render --draft"
    assert by_name["render"].details["format"] == FORMAT
    assert by_name["render"].details["encoder"] == recipe.environment.encoder
    assert by_name["edit"].details == {"revision": "a1"}
    assert by_name["edit"].actor == "user"


def test_a_rebuild_matches_the_video_and_touches_nothing_but_the_rebuilt_folder(
    folder, video
):
    stamps = folder.artifacts / "stamps"
    before = {path.name: path.read_bytes() for path in stamps.glob("*.json")}
    head = (folder.artifacts / "edits/head.json").read_bytes()
    place = folder.output / "rebuilt"
    place.mkdir()
    (place / video.name).write_bytes(b"stale")
    (place / "other.mp4").write_bytes(b"stale")
    assert pmag("recipe", "rebuild", video.name)["identical"] is True
    assert not (place / "other.mp4").exists()
    assert not (folder.root / "Exports").exists()
    assert (folder.artifacts / "edits/head.json").read_bytes() == head
    assert {path.name: path.read_bytes() for path in stamps.glob("*.json")} == before


def change_song(folder):
    ffmpeg("-y", "-f", "lavfi", "-i", "sine=f=900:d=4", song_path(folder))


def change_original(folder):
    (folder.root / "a.mp4").write_bytes(b"other")


def change_fingerprints(folder, video):
    changed = kept(folder, video)
    changed.render_fingerprints["presets"] = "b2:other"
    changed.render_fingerprints["extra"] = "b2:more"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")


@pytest.mark.parametrize(
    ("change", "named"),
    [
        (lambda folder, video: change_song(folder), "the song changed"),
        (lambda folder, video: change_original(folder), "the original a.mp4"),
        (change_fingerprints, "extra, presets"),
    ],
    ids=["song", "original", "fingerprint"],
)
def test_a_rebuild_refuses_an_input_that_changed(folder, video, change, named):
    change(folder, video)
    result = CliRunner().invoke(app, ["recipe", "rebuild", video.name])
    assert result.exit_code == 1
    assert named in result.stderr
    assert "changed since it was made" in result.stderr


def test_a_rebuild_after_clean_makes_the_proxies_again(folder, video):
    pmag("clean")
    assert pmag("recipe", "rebuild", video.name)["rebuilt"].endswith(video.name)


def test_a_rebuild_warns_about_proxies_that_differ_and_does_not_refuse(folder, video):
    changed = kept(folder, video)
    proxy = next(each for each in changed.inputs if each.role == "proxy")
    proxy.sha256 = "sha256:00"
    changed.render_fingerprints[recipes.CLIPS_KEY] = "b2:other"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    warnings = pmag("recipe", "rebuild", video.name)["warnings"]
    assert any("is not the one the video was made with" in w for w in warnings)
    assert any("proxies are made with other settings" in w for w in warnings)


def test_a_final_render_writes_a_recipe_without_proxies_that_a_rebuild_matches(folder):
    [final] = pmag("render", "--final")["files"]
    name = final.rsplit("/", 1)[1]
    recipe = Recipe.load(recipes_folder(folder) / f"{name[:-4]}.json")
    assert recipe.video.final is True
    assert {each.role for each in recipe.inputs} == {"original", "song"}
    assert recipe.steps[-1].command == "pmag render --final"
    proxy = next(folder.analysis.glob("proxies/*.mp4"))
    result = pmag("recipe", "rebuild", name, "--fresh")
    assert result["identical"] is True
    assert proxy.exists()


def test_a_final_rebuild_is_not_refused_when_the_proxies_were_made_differently(folder):
    [final] = pmag("render", "--final")["files"]
    path = recipes_folder(folder) / f"{final.rsplit('/', 1)[1][:-4]}.json"
    changed = Recipe.load(path)
    changed.render_fingerprints[recipes.CLIPS_KEY] = "b2:other"
    changed.save(path)
    result = pmag("recipe", "rebuild", changed.video.name)
    assert result["identical"] is True
    assert not any("proxies" in warning for warning in result["warnings"])


def test_a_fresh_rebuild_empties_what_a_render_reuses_and_nothing_else(folder, video):
    cache = folder.state / "cache"
    kept_places = [
        "features",
        "captions",
        "references",
        "watch",
        "thumbnails",
        "sounds",
    ]
    for name in [*kept_places, "segments"]:
        (cache / name).mkdir(parents=True, exist_ok=True)
        (cache / name / "x").write_bytes(b"x")
    (cache / "hashes.json").write_bytes(b"{}")
    proxy = next(folder.analysis.glob("proxies/*.mp4"))
    before = proxy.stat().st_mtime_ns
    assert pmag("recipe", "rebuild", video.name, "--fresh")["identical"] is True
    assert proxy.stat().st_mtime_ns != before
    assert not (cache / "segments" / "x").exists()
    assert all((cache / name / "x").exists() for name in kept_places)
    assert (cache / "hashes.json").exists()


def test_a_fresh_rebuild_is_refused_for_an_editor_session(folder, video, monkeypatch):
    (folder.state / "cache/segments").mkdir(parents=True, exist_ok=True)
    (folder.state / "cache/segments/x").write_bytes(b"x")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    result = CliRunner().invoke(app, ["recipe", "rebuild", video.name, "--fresh"])
    assert result.exit_code == 1
    assert "Only the user empties the cache" in result.stderr
    assert (folder.state / "cache/segments/x").exists()


@pytest.mark.parametrize("relative", [False, True], ids=["absolute", "relative"])
def test_a_rebuild_that_differs_compares_the_file_that_was_found(
    folder, video, monkeypatch, relative
):
    moved = folder.root / video.name
    ffmpeg("-y", "-i", video, "-c:v", "libx264", "-crf", "40", moved)
    video.unlink()
    changed = kept(folder, video)
    changed.video.sha256 = "sha256:00"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    monkeypatch.chdir(folder.root)
    result = pmag("recipe", "rebuild", moved.name if relative else moved)
    assert result["identical"] is False
    assert result["frames"][0] == result["frames"][1] > 0
    assert result["picture_difference"] is not None


def test_a_rebuild_says_when_the_video_it_was_made_from_is_gone(folder, video):
    changed = kept(folder, video)
    changed.video.sha256 = "sha256:00"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    video.unlink()
    result = pmag("recipe", "rebuild", video.name)
    assert result["identical"] is False
    assert result["frames"] is None and result["picture_difference"] is None
    assert any(
        "is gone, so only its hash was compared" in w for w in result["warnings"]
    )


def test_a_rebuild_warns_when_the_surroundings_are_not_the_ones_of_the_recipe(
    folder, video
):
    changed = kept(folder, video)
    changed.environment.python = "2.7"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    warnings = pmag("recipe", "rebuild", video.name)["warnings"]
    assert any("environment.python was 2.7 and is now" in each for each in warnings)


def change_revision(recipe):
    recipe.revision["clips"][0]["out"] += 1


def change_surroundings(recipe):
    recipe.environment.python = "2.7"
    recipe.packages["numpy"] = "0"


@pytest.mark.parametrize(
    ("change", "places"),
    [
        (change_revision, ["revision.clips.0.out"]),
        (change_surroundings, ["environment.python", "packages.numpy"]),
        (lambda recipe: setattr(recipe.video, "name", "Other.mp4"), []),
    ],
    ids=["cut", "surroundings", "video"],
)
def test_a_diff_names_the_places_that_differ_and_leaves_the_video_out(
    folder, video, change, places
):
    other = kept(folder, video).model_copy(deep=True)
    change(other)
    other.save(recipes_folder(folder) / "Other.json")
    found = pmag("recipe", "diff", video.name, "Other")["differences"]
    assert [each["place"] for each in found] == places
    assert all(each["a"] != each["b"] for each in found)


def test_a_diff_reports_only_the_steps_one_side_lacks(folder, video):
    other = kept(folder, video).model_copy(deep=True)
    other.steps = [step for step in other.steps if step.name != "song"]
    other.save(recipes_folder(folder) / "Other.json")
    found = pmag("recipe", "diff", video.name, "Other")["differences"]
    assert [each["place"] for each in found] == ["steps.song: pmag song"]


@pytest.mark.parametrize("command", ["diff", "rebuild"])
def test_a_video_without_a_recipe_is_refused_by_diff_and_rebuild(
    folder, video, command
):
    unknown = "trip-reels_vertical-r3-draft-0123abcd.mp4"
    others = [video.name] if command == "diff" else []
    result = CliRunner().invoke(app, ["recipe", command, *others, unknown])
    assert result.exit_code == 1
    assert "made before recipes were kept" in result.stderr


def test_a_video_name_without_a_recipe_says_what_the_name_tells(folder):
    name = "trip-reels_vertical-r3b-draft-0123abcd.mp4"
    found = recipes.find(folder, name)
    assert found == Known(
        name=name, format=FORMAT, revision=3, alternative="b", final=False
    )
    text = CliRunner().invoke(app, ["recipe", "show", name]).stdout
    assert "Its name says: draft, format reels_vertical, revision 3b" in text
    with pytest.raises(UserError, match="Fix:"):
        recipes.find(folder, "nothing.mp4")


def test_an_editor_session_does_not_hash_files_outside_the_folder(
    folder, tmp_path, monkeypatch
):
    outside = tmp_path / "Outside.mp4"
    outside.write_bytes(b"private")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    with pytest.raises(UserError, match="outside the folder"):
        recipes.find(folder, str(outside))


def test_a_recipe_file_is_found_by_its_path(folder, video):
    path = recipes_folder(folder) / f"{video.stem}.json"
    assert recipes.find(folder, str(path)).video.name == video.name


def test_the_recipes_are_listed_newest_first_and_unreadable_ones_are_skipped(
    folder, video
):
    other = kept(folder, video).model_copy(deep=True)
    other.video.name = "Newer.mp4"
    other.video.made_at = other.video.made_at.replace(year=2099)
    other.save(recipes_folder(folder) / "Newer.json")
    (recipes_folder(folder) / "Broken.json").write_text("{")
    names = [each["name"] for each in pmag("recipe", "list")["recipes"]]
    assert names == ["Newer.mp4", video.name]


def test_the_summary_names_the_video_steps_actor_binding_inputs_and_what_is_not_exact(
    folder, video
):
    recipe = kept(folder, video)
    text = recipes.summary(recipe)
    assert f"{video.name}: draft, {FORMAT}, {recipe.video.sha256[7:19]}" in text[0]
    assert text[1].startswith("1. scan: pmag scan, ")
    assert "carries over" in text[1]
    assert (
        f"song: .pocketmagpie/workflows/first/artifacts/audio/song.flac {recipe.inputs[-1].sha256[7:19]}"
        in text
    )
    assert not any(line.startswith("Not exact:") for line in text)
    recipe.video.final = True
    recipe.steps[0].actor = "claude"
    recipe.steps[-1].carries_over = False
    recipe.steps[-1].rule = "clip 1: s1"
    recipe.not_exact = ["Text is drawn with fonts."]
    lines = recipes.summary(recipe)
    assert lines[0].split(": ")[1].startswith("final")
    assert lines[1].startswith("1. scan: pmag scan, claude, ")
    assert lines[len(recipe.steps)].endswith("bound to the footage: clip 1: s1")
    assert lines[-1] == "Not exact: Text is drawn with fonts."


def test_a_second_hash_of_an_unchanged_file_is_not_computed_again(
    folder, video, monkeypatch
):
    computed = []

    def count(path):
        computed.append(path)
        return "0" * 64

    monkeypatch.setattr("pocketmagpie.recipes.file_sha256", count)
    path = folder.root / "b.mov"
    recipes.full_hash(folder, path)
    recipes.full_hash(folder, path)
    assert len(computed) == 1
    path.write_bytes(path.read_bytes() + b"x")
    recipes.full_hash(folder, path)
    assert len(computed) == 2


def test_the_largest_difference_is_the_worst_frame_on_average_and_the_biggest_gap():
    a = np.zeros((2, 4), np.uint8)
    b = np.array([[0, 0, 0, 0], [4, 4, 0, 0]], np.uint8)
    assert recipes._picture_difference(a, b) == recipes._picture_difference(b, a) == 2
    assert recipes._picture_difference(a, a[:0]) == 0
    x = np.array([0, 0.5, -0.5], np.float32)
    y = np.array([0, 0.25, 0.25, 9], np.float32)
    assert recipes._sound_difference(x, y) == 0.75
    assert recipes._sound_difference(x, x[:0]) == 0


def test_a_video_that_is_not_bit_exact_or_draws_text_says_so(folder):
    settings = {"font": "Helvetica", "fonts": [], "words": "Hi"}
    use = SimpleNamespace(effect="text", settings=settings)
    cut = SimpleNamespace(effects=[use], clips=[])
    where = recipes.environment().model_copy(update={"encoder": "h264_videotoolbox"})
    found = recipes.not_exact(cut, where)
    assert len(found) == 2
    assert found[0].startswith("h264_videotoolbox is not bit-exact")
    assert found[1].startswith("Text outside the font set")
    plain = where.model_copy(update={"encoder": "libx264"})
    assert recipes.not_exact(SimpleNamespace(effects=[], clips=[]), plain) == []


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({}, False),
        ({"font": "Helvetica"}, True),
        ({"body_font": "Helvetica"}, True),
        ({"captions": ["Caf\u00e9"]}, True),
        ({"stories": [{"title": "", "text": "Caf\u00e9"}]}, True),
    ],
)
def test_a_front_page_with_other_fonts_or_letters_says_so(changed, says):
    settings = {
        "name": "The Magpie Post",
        "headline": ["Found"],
        "line": [],
        "stories": [{"title": "", "text": "Nothing else happened."}],
        "captions": [],
        "font": "Playfair Display Black",
        "body_font": "Playfair Display",
    }
    then = transitions.Then(transition="front_page", settings=settings | changed)
    cut = SimpleNamespace(
        effects=[], clips=[SimpleNamespace(then=then, making_of=None)]
    )
    where = recipes.environment().model_copy(update={"encoder": "libx264"})
    assert bool(recipes.not_exact(cut, where)) is says


def test_a_video_made_again_with_other_bytes_gets_a_new_recipe(folder, video):
    video.unlink()
    shutil.copy(folder.root / "a.mp4", video)
    pmag("render")
    assert kept(folder, video).video.sha256 == recipes.full_hash(folder, video)
