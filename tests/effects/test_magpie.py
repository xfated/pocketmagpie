import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie import effects, recipe_apply
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.layers import magpie as drawing
from pocketmagpie.layers.magpie_motion import Action, arrival_seconds, bird_at
from pocketmagpie.presets import config, presets
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_inputs
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, fingerprint, open_folder
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 180, 320
SECONDS = 1
PAN_PIXELS_A_FRAME = 2
SOURCE_HEIGHT = 640
BIRD = {"x": 0.6, "y": 0.6, "size": 0.15, "shadow": 0}
SMALL = {
    "draft": {"long_edge": HEIGHT},
    "formats": {"reels_vertical": {"long_edge": HEIGHT, "max_upscale": 2}},
}


def panning_clip(path):
    seed = np.random.default_rng(1).integers(60, 200, (80, 100), np.uint8)
    size = (100 * 8, SOURCE_HEIGHT)
    texture = cv2.resize(seed, size, interpolation=cv2.INTER_CUBIC)
    picture = path.with_suffix(".png")
    cv2.imwrite(str(picture), texture)
    pan = f"crop=360:{SOURCE_HEIGHT}:{2 * PAN_PIXELS_A_FRAME}*n:0"
    looped = ["-loop", "1", "-framerate", str(FPS), "-i", picture, "-t", "2"]
    ffmpeg(*looped, "-vf", pan, "-pix_fmt", "yuv420p", path)
    picture.unlink()


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        panning_clip(made / "a.mp4")
        photo = ["-f", "lavfi", "-i", "color=gray:s=360x640", "-frames:v", "1"]
        ffmpeg(*photo, made / "b.jpg")
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets=SMALL).save(folder.state / "folder.json")
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
            song_and_lengths(folder)

    return shared_template("magpie", build)


@pytest.fixture
def folder(tmp_path, trip):
    import shutil

    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def build(*settings, dry_run=False):
    uses = [
        {"effect": "magpie", "from": 0, "to": SECONDS, "settings": each}
        for each in settings
    ]
    plan = {"clips": [{"clip": "c001", "in": 0, "until": SECONDS}], "effects": uses}
    return pmag("build", json.dumps(plan), *(["--dry-run"] if dry_run else []))


def pictures():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3).astype(int)


def places(with_it, without):
    found = []
    for one, other in zip(with_it, without, strict=True):
        rows, columns = np.nonzero(np.abs(one - other).max(axis=2) > 40)
        assert len(rows) > 20
        found.append((columns.max(), rows.min()))
    return np.array(found)


def inputs(folder):
    return render_inputs(folder, load_revision(folder))


def test_it_is_off_and_the_switch_leaves_a_video_without_one_as_it_is(folder):
    build()
    assert not presets(folder).magpie.hidden_in_videos
    before = inputs(folder)
    pmag("magpie", "--hide")
    assert inputs(folder) == before
    without = presets(folder).model_dump(
        exclude={"proxy", "graded_copy", "signoff", "magpie"}
    )
    assert before["presets"] == fingerprint(without)


def test_the_switch_shows_it_and_leaves_it_out_without_a_rebuild(folder):
    build()
    plain = pictures()
    built = build(BIRD)
    assert "Fix: pmag magpie --hide" in " ".join(built["warnings"])
    assert np.array_equal(pictures(), plain)
    assert "magpie" not in inputs(folder)
    pmag("magpie", "--hide")
    assert "magpie" in inputs(folder)
    places(pictures(), plain)


@pytest.mark.parametrize(("follow", "moved"), [("scene", 1), ("here", 1), ("none", 0)])
def test_it_stays_on_its_perch_as_the_camera_pans(folder, follow, moved):
    pmag("magpie", "--hide")
    build()
    plain = pictures()
    build(BIRD | {"follow": follow, "does": "walk", "from_x": 0.6})
    found = places(pictures(), plain)
    shrunk = HEIGHT / SOURCE_HEIGHT
    frames = np.arange(len(found))
    across = -moved * 2 * PAN_PIXELS_A_FRAME * shrunk * frames
    expected = found[0] + np.stack([across, np.zeros(len(found))], axis=1)
    assert np.abs(found - expected).max() <= 2


def test_a_second_one_is_warned_about(folder):
    pmag("magpie", "--hide")
    [warning] = build(BIRD, BIRD | {"x": 0.3}, dry_run=True)["warnings"]
    assert "one is enough" in warning


def test_one_that_follows_stays_inside_its_shot_and_one_that_does_not_need_not(folder):
    pmag("magpie", "--hide")
    shots = [
        {"clip": "c001", "in": 0, "until": 1},
        {"clip": "c001", "in": 1, "until": 2},
    ]
    use = {"effect": "magpie", "from": 0.5, "to": 1.5, "settings": dict(BIRD)}
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))
    shown = fails("render", "--draft")
    assert "the magpie stays on one shot" in shown
    assert "give times inside 0.5 to 1 s" in shown
    use["settings"]["follow"] = "none"
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))
    pmag("render", "--draft")


def test_it_stays_where_it_is_on_a_photo(folder):
    pmag("magpie", "--hide")
    standing = BIRD | {"does": "walk", "from_x": 0.6}
    use = {"effect": "magpie", "from": 0, "to": SECONDS, "settings": standing}
    plan = {"clips": [{"clip": "c002", "in": 0, "until": SECONDS}]}
    pmag("build", json.dumps(plan | {"effects": []}))
    plain = pictures()
    pmag("build", json.dumps(plan | {"effects": [use]}))
    found = places(pictures(), plain)
    assert np.abs(found - found[0]).max() <= 2


def command(*args):
    return pmag("magpie", *args)


def test_the_command_sets_this_video_or_every_video(tmp_path):
    open_folder(tmp_path)
    assert command() == {
        "magpie": {"hidden_in_videos": False},
        "folder_overrides": [],
        "placed": [],
    }
    assert command("--hide", "--every-video", "--dry-run")["magpie"]["hidden_in_videos"]
    assert config().presets == {}
    command("--hide", "--every-video")
    assert config().presets == {"magpie": {"hidden_in_videos": True}}
    assert not command("--no-hide")["magpie"]["hidden_in_videos"]
    answer = command("--hide", "--every-video")
    assert not answer["magpie"]["hidden_in_videos"]
    assert answer["folder_overrides"] == ["hidden_in_videos"]
    assert "no magpie" in CliRunner().invoke(app, ["magpie"]).stdout


def test_the_command_says_where_the_cut_has_one(folder):
    build(BIRD | {"does": "peck"})
    assert command()["placed"] == [{"from": 0, "to": 1, "shot": 1, "does": "peck"}]


def checked(**settings):
    return effects.check("magpie", settings)


@pytest.mark.parametrize(
    ("settings", "says"),
    [
        ({"from_x": 0.2}, "stays where it is"),
        ({"does": "peck", "from_y": 0.2}, "stays where it is"),
        ({"does": "walk", "x": 0.2, "from_x": 0.8, "faces": "right"}, "goes left"),
    ],
)
def test_settings_that_contradict_each_other_are_refused(settings, says):
    with pytest.raises(ValueError, match=says):
        checked(**settings)


def facing(settings, tmp_path):
    on = effects.Canvas(WIDTH, HEIGHT, FPS, 0, 1, tmp_path, 0, FPS, "effect")
    effects.filters(
        effects.Use(effect="magpie", to=1, settings=settings, **{"from": 0}), on
    )
    [made] = tmp_path.glob("magpie-*.mkv")
    raw = run_tool("ffmpeg", "-i", made, "-pix_fmt", "rgba", "-f", "rawvideo")
    last = np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 4)[-1].astype(int)
    opaque = last[..., 3] > 200
    white = np.nonzero(opaque & (last[..., :3].min(axis=2) > 170))[1].mean()
    blue = np.nonzero(opaque & (last[..., 2] - last[..., 0] > 50))[1].mean()
    return "right" if white > blue else "left"


@pytest.mark.parametrize(
    ("settings", "way"),
    [
        ({}, "right"),
        ({"faces": "left"}, "left"),
        ({"does": "walk", "x": 0.3, "from_x": 0.8}, "left"),
        ({"does": "walk", "x": 0.7, "from_x": 0.2}, "right"),
        ({"does": "walk", "faces": "left"}, "left"),
    ],
)
def test_it_faces_as_told_or_the_way_it_goes(settings, way, tmp_path):
    assert facing({"size": 0.3, "shadow": 0} | settings, tmp_path) == way


START, END = (20.0, 100.0), (300.0, 200.0)
LASTS = 2.0


@pytest.mark.parametrize("does", ["sit", "walk", "peck", "land", "fly"])
def test_each_thing_it_does_ends_where_told_with_the_moving_ones_from_their_start(does):
    action = Action(does, START, END, 0.5, LASTS)
    first, last = bird_at(action, 0), bird_at(action, LASTS)
    moving = does in ("walk", "land", "fly")
    assert (first.x, first.y) == pytest.approx(START if moving else END)
    assert (last.x, last.y) == pytest.approx(END)
    assert 0 < arrival_seconds(action) <= LASTS
    assert last.on_the_ground == (does != "fly")


@pytest.mark.parametrize("does", ["sit", "walk", "peck", "land", "fly"])
def test_its_drawing_stays_near_where_it_is_and_its_feet_are_at_y(does):
    size = (400, 300)
    action = Action(does, (200.0, 200.0), (200.0, 200.0), 1.0, LASTS)
    look = drawing.Look((255, 255, 255), 0, (0, 0, 0), 0, 0)
    for at in np.linspace(0, LASTS, 9):
        bird = bird_at(action, at)
        frame = drawing.Frame((bird,), 1.0, False, drawing.STILL)
        rows, columns = np.nonzero(drawing.picture(frame, look, size)[..., 3] > 128)
        assert bird.x - 160 < columns.min() < columns.max() < bird.x + 80
        assert bird.y - 160 < rows.min() < rows.max() < bird.y + 80
        if does == "walk":
            assert rows.max() == pytest.approx(bird.y, abs=3)


def test_a_recipe_leaves_the_magpie_behind_because_its_spot_was_the_old_clips():
    use = effects.Use(effect="magpie", to=1, settings={}, **{"from": 0})
    kept, [dropped] = recipe_apply._lay_effects([use], 90, 3, FPS)
    assert not kept
    assert "old clip" in dropped.why
