import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie import effects, recipe_apply
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.layers import chase as drawing
from pocketmagpie.layers.chase_assets import Assets, assets
from pocketmagpie.layers.chase_motion import (
    SEARCH_STEP,
    Variation,
    View,
    bird_at,
    cat_at,
    dust_at,
    feather_at,
    gallop,
    shown_between,
    variation,
)
from pocketmagpie.presets import config, presets
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_inputs
from pocketmagpie.scan import scan
from pocketmagpie.state import FolderSettings, fingerprint, open_folder
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 180, 320
SECONDS = 2
CHASES = list(assets().chases)
SHAPES = {"9:16": (WIDTH, HEIGHT), "16:9": (HEIGHT, WIDTH)}
SIZES = 0.03, 0.4
PACE = 1
PAN_PIXELS_A_FRAME = 2
SOURCE_HEIGHT = 640
CHASE = {"size": 0.4, "y": 0.6, "pace": 2, "shadow": 0}
STILL_FRAMES = 24
SMALL = {
    "draft": {"long_edge": HEIGHT},
    "formats": {"reels_vertical": {"long_edge": HEIGHT, "max_upscale": 2}},
}


def stage_for(size, share=0.13, way=1, seed=0, at=(0.5, 0.85), light=(255,) * 3):
    width, height = size
    ppu = share * height / assets().cat.length
    ground = (at[0] * width, at[1] * height)
    return drawing.Stage(ppu, ground, way, 0.32, light, seed)


def view_for(size, stage):
    width, height = size
    x, y = stage.ground
    return View(
        -x / stage.ppu,
        (width - x) / stage.ppu,
        -y / stage.ppu,
        (height - y) / stage.ppu,
    )


def moment(name, at, varied=None, pace=PACE):
    run = assets().chases[name]
    varied = varied or Variation()
    return drawing.Frame(
        cat_at(run, at, pace, varied),
        bird_at(run, at, pace, varied),
        dust_at(run, at),
        feather_at(run, at),
        drawing.STILL,
    )


def span(name, size, share):
    stage = stage_for(size, share)
    run = assets().chases[name]
    return shown_between(run, PACE, Variation(), view_for(size, stage))


def animals_alone(frame):
    return frame._replace(dust=(), feather=None)


@pytest.mark.parametrize("name", CHASES)
@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("share", SIZES)
def test_each_chase_enters_from_outside_and_leaves(name, shape, share):
    size = SHAPES[shape]
    stage = stage_for(size, share)._replace(shadow=0)
    enters, leaves = span(name, size, share)
    for at in (enters - SEARCH_STEP, leaves + SEARCH_STEP, leaves + 1):
        frame = animals_alone(moment(name, at))
        assert not drawing.picture(frame, stage, size).any(), at
    middle = animals_alone(moment(name, (enters + leaves) / 2))
    assert drawing.picture(middle, stage, size).any()


def test_left_mirrors_right():
    size = (WIDTH * 4, HEIGHT * 4)
    frame = moment("over", 0.6)
    right = drawing.picture(frame, stage_for(size, 0.2, at=(0.3, 0.85)), size)
    left = drawing.picture(frame, stage_for(size, 0.2, way=-1, at=(0.7, 0.85)), size)
    apart = np.abs(right[:, ::-1].astype(int) - left).max(axis=2) > 64
    assert right.any()
    assert apart.sum() < 0.03 * (right[..., 3] > 0).sum()


def test_the_seed_changes_the_drawing_and_the_same_seed_does_not():
    size = SHAPES["9:16"]

    def drawn(seed):
        frame = moment("pounce", 0.76, variation(seed))
        return drawing.picture(frame, stage_for(size, 0.3, seed=seed), size).tobytes()

    assert drawn(1) == drawn(1)
    assert drawn(1) != drawn(2)


def layer_frames(cache, fps, seconds=SECONDS):
    canvas = effects.Canvas(
        WIDTH, HEIGHT, fps, 0, seconds, cache, 0, seconds * fps, "effect"
    )
    use = effects.Use(effect="magpie", to=seconds, settings=CHASE, **{"from": 0})
    effects.filters(use, canvas)
    [made] = cache.glob("chase-*.mkv")
    raw = run_tool("ffmpeg", "-i", made, "-pix_fmt", "rgba", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 4)


def test_the_same_moment_is_drawn_the_same_at_any_frame_rate_smears_too(tmp_path):
    slow = layer_frames(tmp_path / "30", FPS)
    fast = layer_frames(tmp_path / "60", 2 * FPS)
    assert slow.any()
    assert np.array_equal(fast[::2], slow)


def opaque_colours(picture):
    solid = picture[picture[..., 3] == 255][:, :3]
    found, counts = np.unique(solid, axis=0, return_counts=True)
    return {tuple(int(n) for n in each) for each in found[counts > 0.02 * len(solid)]}


def test_the_colours_drawn_are_the_assets_and_light_multiplies_them():
    size = SHAPES["9:16"]
    named = {
        tuple(int(text[i : i + 2], 16) for i in (1, 3, 5))
        for text in assets().colours.values()
    }
    frame = moment("pounce", 0.4)
    drawn = drawing.picture(frame, stage_for(size, 0.4), size)
    assert opaque_colours(drawn) and opaque_colours(drawn) <= named
    dim = drawing.picture(frame, stage_for(size, 0.4, light=(128, 128, 128)), size)
    halved = {tuple(round(n * 128 / 255) for n in colour) for colour in named}
    assert opaque_colours(dim) <= halved


def test_the_paws_touch_the_ground_while_it_runs():
    size = (1000, 1000)
    stage = stage_for(size, 0.25, at=(0.5, 0.8))._replace(shadow=0)
    frame = animals_alone(moment("pounce", 0.3))
    away = frame.bird._replace(body=frame.bird.body._replace(x=10_000))
    lowest = []
    for step in range(12):
        body = frame.cat.body._replace(x=0, height=0, turn=0, stretch=0, smear=0)
        pose = tuple(float(n) for n in gallop(step / 12))
        cat = frame.cat._replace(body=body, pose=pose, ghosts=())
        picture = drawing.picture(frame._replace(cat=cat, bird=away), stage, size)
        lowest.append(np.nonzero(picture[..., 3].max(axis=1) > 127)[0].max())
    ground = stage.ground[1]
    assert max(lowest) <= ground + 1
    assert max(lowest) >= ground - 3


@pytest.mark.parametrize(
    "broken",
    [
        lambda data: data["cat"]["gallop"].append("nap"),
        lambda data: data["chases"]["over"]["cat"]["x"].reverse(),
        lambda data: data["cat"]["stripe"].update(path="L 1 2"),
        lambda data: data["colours"].pop("ink"),
        lambda data: data["chases"]["over"]["bird"].update(x=[[0, 1], [1, 1]]),
    ],
    ids=["pose", "order", "path", "colour", "standing"],
)
def test_broken_assets_are_refused(broken):
    data = assets().model_dump(mode="json")
    Assets.model_validate(data)
    broken(data)
    with pytest.raises(ValueError):
        Assets.model_validate(data)


def panning_clip(path):
    seed = np.random.default_rng(1).integers(60, 200, (80, 100), np.uint8)
    size = (100 * 8, SOURCE_HEIGHT)
    texture = cv2.resize(seed, size, interpolation=cv2.INTER_CUBIC)
    picture = path.with_suffix(".png")
    cv2.imwrite(str(picture), texture)
    pan = f"crop=360:{SOURCE_HEIGHT}:{2 * PAN_PIXELS_A_FRAME}*n:0"
    looped = ["-loop", "1", "-framerate", str(FPS), "-i", picture, "-t", "3"]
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
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def build(*settings, dry_run=False, seconds=SECONDS):
    uses = [
        {"effect": "magpie", "from": 0, "to": seconds, "settings": each}
        for each in settings
    ]
    plan = {"clips": [{"clip": "c001", "in": 0, "until": SECONDS}], "effects": uses}
    return pmag("build", json.dumps(plan), *(["--dry-run"] if dry_run else []))


def pictures():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH, 3).astype(int)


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
    built = build(CHASE)
    assert "Fix: pmag magpie --hide" in " ".join(built["warnings"])
    assert np.array_equal(pictures(), plain)
    assert "magpie" not in inputs(folder)
    pmag("magpie", "--hide")
    assert "magpie" in inputs(folder)
    changed = np.abs(pictures() - plain)
    assert changed.max() > 100
    assert changed[0, :, WIDTH // 2 :].max() <= 3


def test_one_that_is_too_short_is_refused_with_a_time_that_works(folder):
    pmag("magpie", "--hide")
    build(CHASE, seconds=0.2)
    refusal = fails("render", "--draft")
    enough = float(refusal.split("at least ")[1].split(" s")[0])
    build(CHASE, seconds=enough)
    pictures()


def cat_columns(with_it, without):
    found = []
    for one, other in zip(with_it, without, strict=True):
        difference = one - other
        rows, columns = np.nonzero(difference[..., 0] - difference[..., 2] > 80)
        whole = len(rows) > 20 and columns.min() > 0 and columns.max() < WIDTH - 1
        found.append((columns.min() + columns.max()) / 2 if whole else None)
    return found


def built_shot(shot, settings):
    use = {"effect": "magpie", "from": 0, "to": SECONDS, "settings": settings}
    pmag("build", json.dumps({"clips": [shot], "effects": []}))
    plain = pictures()
    pmag("build", json.dumps({"clips": [shot], "effects": [use]}))
    return cat_columns(pictures(), plain)


@pytest.mark.parametrize(
    ("more", "moved"),
    [({}, -2), ({"reverse": True}, 2), ({"freeze": True}, 0)],
    ids=["scene", "reverse", "freeze"],
)
def test_the_ground_it_runs_on_moves_with_the_picture(folder, more, moved):
    pmag("magpie", "--hide")
    shot = {"clip": "c001", "in": 0, "until": SECONDS, **more}
    small = CHASE | {"size": 0.12, "pace": 1}
    followed = built_shot(shot, small | {"follow": "scene"})
    on_screen = built_shot(shot, small | {"follow": "none"})
    apart = [
        (frame, one - other)
        for frame, (one, other) in enumerate(zip(followed, on_screen, strict=True))
        if one is not None and other is not None
    ]
    assert len(apart) > 5
    for frame, shift in apart:
        assert abs(shift - moved * frame) <= 4, frame


def test_a_second_one_is_warned_about(folder):
    pmag("magpie", "--hide")
    [warning] = build(CHASE, CHASE | {"x": 0.3}, dry_run=True)["warnings"]
    assert "one is enough" in warning


def test_one_that_follows_stays_inside_its_shot_and_one_that_does_not_need_not(folder):
    pmag("magpie", "--hide")
    shots = [
        {"clip": "c001", "in": 0, "until": 1},
        {"clip": "c001", "in": 1, "until": 2},
    ]
    use = {"effect": "magpie", "from": 0.5, "to": 1.5, "settings": CHASE}
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))
    assert "the chase stays on one shot" in fails("render", "--draft")
    use["settings"] = CHASE | {"follow": "none"}
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))
    pictures()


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
    assert "no chase" in CliRunner().invoke(app, ["magpie"]).stdout


def test_the_command_says_where_the_cut_has_one(folder):
    build(CHASE | {"chase": "tease"})
    placed = {"from": 0, "to": SECONDS, "shot": 1, "chase": "tease"}
    assert command()["placed"] == [placed]


def test_an_unknown_chase_is_refused():
    with pytest.raises(ValueError, match="pounce, over, tease"):
        effects.check("magpie", {"chase": "nap"})


def test_a_recipe_leaves_the_magpie_behind_because_its_spot_was_the_old_clips():
    use = effects.Use(effect="magpie", to=1, settings={}, **{"from": 0})
    kept, [dropped] = recipe_apply._lay_effects([use], 90, 3, FPS)
    assert not kept
    assert "old clip" in dropped.why
