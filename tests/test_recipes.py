import hashlib
import shutil

import pytest
from helpers import CLICKS, cut, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import recipes
from pocketmagpie.assemble import Head, load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.recipes import Known, Recipe, recipes_folder
from pocketmagpie.song import song_path
from pocketmagpie.state import FolderSettings, UserError, open_folder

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


def test_a_draft_render_writes_a_recipe_that_finds_the_video_by_name_or_hash(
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
    assert recipe.render["revision"]

    shown = pmag("recipe", "show", video.name)
    assert shown["video"]["sha256"] == recipe.video.sha256
    assert [step["name"] for step in shown["steps"]][-1] == "render"
    assert pmag("recipe", "list")["recipes"][0]["name"] == video.name

    moved = folder.root / "Elsewhere.mp4"
    shutil.move(video, moved)
    assert pmag("recipe", "show", moved)["video"]["name"] == video.name


def test_an_edit_that_changes_a_clip_is_bound_to_the_footage_and_an_assemble_is_not(
    folder,
):
    first = load_revision(folder)
    changed = first.model_copy(deep=True)
    changed.revision, changed.parent, changed.command = 2, 1, "edit trim"
    changed.clips[1].out = 1.0
    changed.save(revision_path(folder, changed))
    Head(alternative="a", revision=2).save(folder.state / "project/edits/head.json")

    found = recipes.steps(folder, changed, False, FORMAT)
    older, newer = [step for step in found if step.name == "edit"]
    assert (older.carries_over, older.rule) == (True, None)
    assert not newer.carries_over
    assert newer.rule and newer.rule.startswith("clip 2: s2 from 0.5 to 1 s")

    first.command = "build"
    first.save(revision_path(folder, first))
    [older, _] = [
        step
        for step in recipes.steps(folder, changed, False, FORMAT)
        if step.name == "edit"
    ]
    assert not older.carries_over
    assert older.rule and older.rule.count("clip") == len(first.clips)


def test_a_rebuild_matches_the_video_and_touches_nothing_else_until_the_song_changes(
    folder, video
):
    head = (folder.state / "project/edits/head.json").read_bytes()
    stamps = {
        path.name: path.read_bytes()
        for path in (folder.state / "project/stamps").glob("*.json")
    }

    plain = pmag("recipe", "rebuild", video.name)
    assert plain["identical"] is True
    assert (folder.state / "renders/rebuilt" / video.name).exists()
    assert not (folder.root / "Exports").exists()
    assert (folder.state / "project/edits/head.json").read_bytes() == head
    assert {
        path.name: path.read_bytes()
        for path in (folder.state / "project/stamps").glob("*.json")
    } == stamps

    assert pmag("recipe", "rebuild", video.name, "--fresh")["identical"] is True

    ffmpeg("-y", "-f", "lavfi", "-i", "sine=f=900:d=4", song_path(folder))
    result = CliRunner().invoke(app, ["recipe", "rebuild", video.name])
    assert result.exit_code == 1
    assert "the song changed" in result.stderr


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
