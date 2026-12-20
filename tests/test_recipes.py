import hashlib
import json
import shutil
import sys
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import CLICKS, cut, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import recipes
from pocketmagpie.assemble import Edit, Head, load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.insets import Inset, InsetBox
from pocketmagpie.recipes import Known, Recipe, recipes_folder
from pocketmagpie.song import song_path
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.tools import printed_by

REEL = {"long_edge": 256, "max_upscale": 1.58}
SMALL = {"draft": {"long_edge": 512}, "formats": {"reels_vertical": REEL}}
FORMAT = "reels_vertical"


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
        cut(folder, {"look": {"preset": None}})
        pmag("proxies")
        pmag("song", CLICKS)
        [video] = pmag("render")["files"]
    return root, video


@pytest.fixture
def folder(made, tmp_path):
    return open_folder(shutil.copytree(made[0], tmp_path / made[0].name))


@pytest.fixture
def video(made, folder):
    return folder.state / "renders" / made[1].rsplit("/", 1)[1]


def kept(folder, video):
    return Recipe.load(recipes_folder(folder) / f"{video.stem}.json")


def test_a_draft_render_writes_a_recipe_of_the_video_its_inputs_and_steps(
    folder, video
):
    recipe = kept(folder, video)
    assert (
        recipe.video.sha256
        == "sha256:" + hashlib.sha256(video.read_bytes()).hexdigest()
    )
    assert (recipe.video.format, recipe.video.final) == (FORMAT, False)
    originals = {each.path for each in recipe.inputs if each.role == "original"}
    assert originals == {"a.mp4", "b.mov"}
    assert {each.role for each in recipe.inputs} == {"original", "proxy", "song"}
    assert all(each.sha256.startswith("sha256:") for each in recipe.inputs)
    assert [step.number for step in recipe.steps] == list(
        range(1, len(recipe.steps) + 1)
    )
    assert [step.name for step in recipe.steps][-2:] == ["edit", "render"]
    assert recipe.environment.ffmpeg not in ("", "missing")
    assert recipe.render_fingerprints["revision"]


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
    assert recipes_folder(folder).joinpath(f"{video.stem}.json").exists()


def test_a_recipe_that_cannot_be_written_is_a_warning_not_a_failure(
    folder, video, monkeypatch
):
    def refuse(*args):
        raise UserError("no room")

    (recipes_folder(folder) / f"{video.stem}.json").unlink()
    monkeypatch.setattr("pocketmagpie.recipes.write", refuse)
    result = CliRunner().invoke(app, ["render", "--json"])
    assert result.exit_code == 0
    assert "The recipe of" in result.stdout and "no room" in result.stdout


def test_an_original_that_is_missing_is_recorded_with_the_hash_missing(folder):
    first = load_revision(folder)
    shutil.move(folder.root / "a.mp4", folder.root.parent / "a.mp4")
    found = recipes.write(folder, first, FORMAT, folder.root / "b.mov", False, {})
    assert {each.path: each.sha256 for each in found.inputs}["a.mp4"] == "missing"


def edited(folder, command, **changes):
    first = load_revision(folder)
    cut = first.model_copy(deep=True)
    cut.revision, cut.parent, cut.command = first.revision + 1, first.revision, command
    for index, out in changes.items():
        cut.clips[int(index)].out = out
    cut.save(revision_path(folder, cut))
    Head(alternative="a", revision=cut.revision).save(
        folder.state / "project/edits/head.json"
    )
    return cut


def edit_steps(folder, cut):
    return [
        step
        for step in recipes.recipe_steps(folder, cut, False, FORMAT)
        if step.name == "edit"
    ]


def test_an_edit_that_changes_a_clip_is_bound_to_the_footage(folder):
    changed = edited(folder, "edit trim", **{"1": 1.0})
    older, newer = edit_steps(folder, changed)
    assert (older.carries_over, older.rule) == (True, None)
    assert not newer.carries_over
    assert newer.rule and newer.rule.startswith("clip 2: s2 from 0.5 to 1 s")


def test_a_first_revision_that_is_not_an_assemble_is_bound_to_every_clip(folder):
    first = load_revision(folder)
    changed = edited(folder, "edit trim")
    first.command = "build"
    first.save(revision_path(folder, first))
    older, _ = edit_steps(folder, changed)
    assert not older.carries_over
    assert older.rule and older.rule.count("clip") == len(first.clips)


def test_a_later_assemble_carries_over_even_when_the_clips_change(folder):
    changed = edited(folder, "assemble", **{"0": 1.4})
    assert all(step.carries_over for step in edit_steps(folder, changed))


def test_a_rebuild_matches_the_video(folder, video):
    assert pmag("recipe", "rebuild", video.name)["identical"] is True
    assert (folder.state / "renders/rebuilt" / video.name).exists()


def test_a_rebuild_touches_nothing_but_the_rebuilt_folder(folder, video):
    stamps = folder.state / "project/stamps"
    before = {path.name: path.read_bytes() for path in stamps.glob("*.json")}
    head = (folder.state / "project/edits/head.json").read_bytes()
    pmag("recipe", "rebuild", video.name)
    assert not (folder.root / "Exports").exists()
    assert (folder.state / "project/edits/head.json").read_bytes() == head
    assert {path.name: path.read_bytes() for path in stamps.glob("*.json")} == before


def test_a_rebuild_refuses_when_the_song_changed(folder, video):
    ffmpeg("-y", "-f", "lavfi", "-i", "sine=f=900:d=4", song_path(folder))
    result = CliRunner().invoke(app, ["recipe", "rebuild", video.name])
    assert result.exit_code == 1
    assert "the song changed" in result.stderr


def test_a_rebuild_after_clean_makes_the_proxies_again(folder, video):
    pmag("clean")
    assert pmag("recipe", "rebuild", video.name)["rebuilt"].endswith(video.name)


def test_a_rebuild_warns_about_a_proxy_that_differs_and_does_not_refuse(folder, video):
    proxy = next(each for each in kept(folder, video).inputs if each.role == "proxy")
    path = recipes_folder(folder) / f"{video.stem}.json"
    changed = kept(folder, video)
    changed.inputs[changed.inputs.index(proxy)].sha256 = "sha256:00"
    changed.save(path)
    result = pmag("recipe", "rebuild", video.name)
    assert any(
        "is not the one the video was made with" in w for w in result["warnings"]
    )


def test_a_stale_file_in_the_rebuilt_folder_is_not_reused(folder, video):
    place = folder.state / "renders/rebuilt"
    place.mkdir()
    (place / video.name).write_bytes(b"stale")
    (place / "other.mp4").write_bytes(b"stale")
    assert pmag("recipe", "rebuild", video.name)["identical"] is True
    assert not (place / "other.mp4").exists()


def test_a_fresh_rebuild_empties_what_a_render_reuses_and_nothing_else(folder, video):
    cache = folder.state / "cache"
    kept_places = ["features", "captions", "references", "watch", "thumbnails"]
    for name in [*kept_places, "segments"]:
        (cache / name).mkdir(parents=True, exist_ok=True)
        (cache / name / "x").write_bytes(b"x")
    (cache / "hashes.json").write_bytes(b"{}")
    proxy = next(folder.state.glob("proxies/*.mp4"))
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


def test_a_rebuild_of_a_moved_video_compares_the_file_that_was_found(folder, video):
    moved = folder.root / video.name
    ffmpeg("-y", "-i", video, "-c:v", "libx264", "-crf", "40", moved)
    video.unlink()
    changed = kept(folder, video)
    changed.video.sha256 = "sha256:00"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    result = pmag("recipe", "rebuild", moved)
    assert result["identical"] is False
    assert result["picture_difference"] is not None


def test_a_diff_names_the_places_that_differ_and_leaves_the_video_out(folder, video):
    recipe = kept(folder, video)
    other = recipe.model_copy(deep=True)
    other.video.name = "Other.mp4"
    other.revision["clips"][0]["out"] += 1
    other.save(recipes_folder(folder) / "Other.json")

    places = [
        each["place"]
        for each in pmag("recipe", "diff", video.name, "Other")["differences"]
    ]
    assert places == ["revision.clips.0.out"]


def test_a_diff_reports_only_the_steps_one_side_lacks(folder, video):
    recipe = kept(folder, video)
    other = recipe.model_copy(deep=True)
    other.steps = [step for step in other.steps if step.name != "song"]
    other.save(recipes_folder(folder) / "Other.json")
    places = [
        each["place"]
        for each in pmag("recipe", "diff", video.name, "Other")["differences"]
    ]
    assert places == ["steps.song: pmag song"]


def test_a_video_name_without_a_recipe_says_what_the_name_tells(folder):
    name = "trip-reels_vertical-r3b-draft-0123abcd.mp4"
    found = recipes.find(folder, name)
    assert found == Known(
        name=name, format=FORMAT, revision=3, alternative="b", final=False
    )
    text = CliRunner().invoke(app, ["recipe", "show", name]).stdout
    assert "format reels_vertical, revision 3b" in text
    with pytest.raises(UserError, match="Fix:"):
        recipes.find(folder, "nothing.mp4")


def test_clean_keeps_the_recipes(folder, video):
    pmag("clean")
    assert (recipes_folder(folder) / f"{video.stem}.json").exists()


def test_an_editor_session_does_not_hash_files_outside_the_folder(
    folder, tmp_path, monkeypatch
):
    outside = tmp_path / "Outside.mp4"
    outside.write_bytes(b"private")
    monkeypatch.setenv("PMAG_ACTOR", "claude")
    with pytest.raises(UserError, match="outside the folder"):
        recipes.find(folder, str(outside))


def test_the_steps_say_what_ran_when_and_how(folder, video):
    first = load_revision(folder)
    first.actor = "user"
    first.save(revision_path(folder, first))
    recipe = recipes.write(folder, first, FORMAT, video, False, {})
    by_name = {step.name: step for step in recipe.steps}
    assert all(step.carries_over for step in recipe.steps)
    assert all(step.at for step in recipe.steps if step.name != "edit")
    assert by_name["scan"].command == "pmag scan"
    assert by_name["scan"].details["inputs"].startswith("b2:")
    assert set(by_name["proxies"].details) == {"inputs", "a.mp4", "b.mov"}
    assert by_name["render"].command == "pmag render --draft"
    assert by_name["render"].details["format"] == FORMAT
    assert by_name["render"].details["encoder"] == recipe.environment.encoder
    assert by_name["edit"].details == {"revision": "a1"}
    assert by_name["edit"].actor == "user"
    assert [step.number for step in recipe.steps] == list(
        range(1, len(recipe.steps) + 1)
    )


def test_a_final_recipe_names_a_final_render(folder, video):
    recipe = recipes.write(folder, load_revision(folder), FORMAT, video, True, {})
    assert recipe.steps[-1].command == "pmag render --final"
    assert {each.role for each in recipe.inputs} == {"original", "song"}


def test_the_recipe_keeps_the_cut_and_the_presets_it_was_made_with(folder, video):
    cut = load_revision(folder)
    recipe = recipes.write(folder, cut, FORMAT, video, False, {"revision": "b2:x"})
    assert recipe.revision == json.loads(cut.model_dump_json(by_alias=True))
    assert recipe.revision["clips"][0]["in"] == 1
    assert recipe.presets["draft"]["long_edge"] == 512
    assert recipe.render_fingerprints == {"revision": "b2:x"}


def test_an_edit_step_knows_who_made_the_edit_and_when(folder):
    cut = load_revision(folder)
    at = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    Edit(alternative="a", revision=1, at=at, actor="user", command="assemble").append(
        folder.state / "project/history.jsonl"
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


def test_a_clip_rule_gives_the_reason(folder):
    first = load_revision(folder)
    first.clips[0].why = "the best view"
    first.command = "build"
    first.save(revision_path(folder, first))
    [step] = edit_steps(folder, first)
    assert "clip 1: s1 from 1 to 1.5 s, the best view" in step.rule
    assert "clip 2: s2 from 0.5 to 1.25 s, no reason given" in step.rule


def test_a_final_render_writes_a_recipe_without_proxies_that_a_rebuild_matches(folder):
    [final] = pmag("render", "--final")["files"]
    recipe = Recipe.load(
        recipes_folder(folder) / f"{final.rsplit('/', 1)[1][:-4]}.json"
    )
    assert recipe.video.final is True
    assert {each.role for each in recipe.inputs} == {"original", "song"}
    assert recipe.steps[-1].command == "pmag render --final"
    proxy = next(folder.state.glob("proxies/*.mp4"))
    result = pmag("recipe", "rebuild", recipe.video.name, "--fresh")
    assert result["identical"] is True
    assert proxy.exists()


def test_recipe_show_prints_the_video_steps_and_inputs(folder, video):
    text = CliRunner().invoke(app, ["recipe", "show", video.name]).stdout
    recipe = kept(folder, video)
    assert f"{video.name}: draft, {FORMAT}, {recipe.video.sha256[7:19]}" in text
    assert "1. scan: pmag scan" in text
    assert "carries over" in text
    assert (
        f"song: .pocketmagpie/project/audio/song.flac {recipe.inputs[-1].sha256[7:19]}"
        in text
    )
    assert "Not exact:" not in text


def test_a_video_that_cannot_be_reproduced_exactly_says_why(folder, video):
    changed = kept(folder, video)
    changed.not_exact = ["Text is drawn with fonts."]
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    text = CliRunner().invoke(app, ["recipe", "show", video.name]).stdout
    assert text.splitlines()[-1] == "Not exact: Text is drawn with fonts."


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


def test_a_recipe_file_is_found_by_its_path(folder, video):
    path = recipes_folder(folder) / f"{video.stem}.json"
    assert recipes.find(folder, str(path)).video.name == video.name


def test_a_second_hash_of_an_unchanged_file_comes_from_the_cache(folder, video):
    first = recipes.full_hash(folder, video)
    cache = folder.state / "cache/hashes.json"
    kept_hashes = json.loads(cache.read_text())
    key = str(video)
    kept_hashes[key][2] = "sha256:cached"
    cache.write_text(json.dumps(kept_hashes))
    assert recipes.full_hash(folder, video) == "sha256:cached"
    video.write_bytes(video.read_bytes() + b"x")
    assert recipes.full_hash(folder, video) != "sha256:cached"
    assert first.startswith("sha256:")


def test_a_diff_names_what_the_surroundings_changed(folder, video):
    other = kept(folder, video).model_copy(deep=True)
    other.environment.python = "2.7"
    other.packages["numpy"] = "0"
    other.save(recipes_folder(folder) / "Other.json")
    found = pmag("recipe", "diff", video.name, "Other")["differences"]
    assert [(each["place"], each["b"]) for each in found] == [
        ("environment.python", "2.7"),
        ("packages.numpy", "0"),
    ]
    assert found[0]["a"] == recipes.environment().python


def test_a_diff_of_the_same_recipe_says_nothing_differs(folder, video):
    assert pmag("recipe", "diff", video.name, video.name)["differences"] == []


def test_a_diff_of_a_video_without_a_recipe_is_refused(folder, video):
    result = CliRunner().invoke(
        app, ["recipe", "diff", video.name, "trip-reels_vertical-r3-0123abcd.mp4"]
    )
    assert result.exit_code == 1


def test_a_rebuild_warns_when_the_surroundings_are_not_the_ones_of_the_recipe(
    folder, video
):
    changed = kept(folder, video)
    changed.environment.python = "2.7"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    warnings = pmag("recipe", "rebuild", video.name)["warnings"]
    assert any("environment.python was 2.7 and is now" in each for each in warnings)


def test_a_rebuild_refuses_when_a_render_fingerprint_changed_or_is_new(folder, video):
    changed = kept(folder, video)
    changed.render_fingerprints["presets"] = "b2:other"
    changed.render_fingerprints["extra"] = "b2:more"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    result = CliRunner().invoke(app, ["recipe", "rebuild", video.name])
    assert result.exit_code == 1
    assert "presets, extra" in result.stderr or "extra, presets" in result.stderr
    assert "changed since it was made" in result.stderr


def test_a_rebuild_refuses_an_original_that_changed(folder, video):
    (folder.root / "a.mp4").write_bytes(b"other")
    result = CliRunner().invoke(app, ["recipe", "rebuild", video.name])
    assert result.exit_code == 1
    assert "the original a.mp4" in result.stderr


def test_a_rebuild_of_a_video_without_a_recipe_is_refused(folder):
    name = "trip-reels_vertical-r3-draft-0123abcd.mp4"
    result = CliRunner().invoke(app, ["recipe", "rebuild", name])
    assert result.exit_code == 1
    assert "made before recipes were kept" in result.stderr


def test_a_rebuild_makes_the_folders_it_needs(folder, video):
    shutil.rmtree(folder.state / "renders")
    assert pmag("recipe", "rebuild", video.name)["identical"] is True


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


def test_a_rebuild_that_differs_reports_frames_and_the_largest_differences(
    folder, video
):
    changed = kept(folder, video)
    changed.video.sha256 = "sha256:00"
    changed.save(recipes_folder(folder) / f"{video.stem}.json")
    result = pmag("recipe", "rebuild", video.name)
    frames = result["frames"]
    assert frames[0] == frames[1] > 0
    assert result["picture_difference"] == 0
    assert result["sound_difference"] == 0


def test_the_largest_picture_difference_is_the_worst_frame_on_average():
    a = np.zeros((2, 4), np.uint8)
    b = np.array([[0, 0, 0, 0], [4, 4, 0, 0]], np.uint8)
    assert recipes._picture_difference(a, b) == 2
    assert recipes._picture_difference(b, a) == 2
    assert recipes._picture_difference(a, a[:0]) == 0


def test_the_largest_sound_difference_is_the_biggest_gap_of_any_sample():
    a = np.array([0, 0.5, -0.5], np.float32)
    b = np.array([0, 0.25, 0.25, 9], np.float32)
    assert recipes._sound_difference(a, b) == 0.75
    assert recipes._sound_difference(a, a[:0]) == 0


def test_a_video_that_is_not_bit_exact_or_draws_text_says_so(folder):
    cut = SimpleNamespace(effects=[SimpleNamespace(effect="text")])
    where = recipes.environment().model_copy(update={"encoder": "h264_videotoolbox"})
    found = recipes.not_exact(cut, where)
    assert len(found) == 2
    assert found[0].startswith("h264_videotoolbox is not bit-exact")
    assert found[1].startswith("Text is drawn")
    plain = where.model_copy(update={"encoder": "libx264"})
    assert recipes.not_exact(SimpleNamespace(effects=[]), plain) == []


def test_printed_by_gives_what_a_program_prints_and_nothing_when_it_fails():
    assert printed_by(sys.executable, "-c", "print('hi')") == "hi\n"
    assert printed_by(sys.executable, "-c", "print('hi'); raise SystemExit(1)") is None
    assert printed_by("/nonexistent/program") is None


def test_a_summary_names_the_actor_the_binding_and_a_final_video(folder, video):
    recipe = kept(folder, video)
    recipe.video.final = True
    recipe.steps[0].actor = "claude"
    recipe.steps[-1].carries_over = False
    recipe.steps[-1].rule = "clip 1: s1"
    lines = recipes.summary(recipe)
    assert lines[0].split(": ")[1].startswith("final")
    assert lines[1].startswith("1. scan: pmag scan, claude, ")
    assert lines[len(recipe.steps)].endswith("bound to the footage: clip 1: s1")
    known = Known(name="x.mp4", format=FORMAT, revision=2, alternative="a", final=True)
    assert (
        recipes.summary(known)[1]
        == f"Its name says: final, format {FORMAT}, revision 2a."
    )
