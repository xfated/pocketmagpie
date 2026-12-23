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
from pocketmagpie.layers.magpie_motion import (
    Action,
    Bird,
    arrival_seconds,
    bird_at,
)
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
BIRD = {"x": 0.6, "y": 0.6, "size": 0.15, "shadow": 0, "colour": "white"}
STILL_FRAMES = 16
PATCH_WIDE, PATCH_HIGH, PATCH_TOP, PATCH_LEFT = 260, 260, 190, 20
SMALL = {
    "draft": {"long_edge": HEIGHT},
    "formats": {"reels_vertical": {"long_edge": HEIGHT, "max_upscale": 2}},
}


def panning_clip(path, fps=FPS):
    seed = np.random.default_rng(1).integers(60, 200, (80, 100), np.uint8)
    size = (100 * 8, SOURCE_HEIGHT)
    texture = cv2.resize(seed, size, interpolation=cv2.INTER_CUBIC)
    picture = path.with_suffix(".png")
    cv2.imwrite(str(picture), texture)
    pan = f"crop=360:{SOURCE_HEIGHT}:{2 * PAN_PIXELS_A_FRAME}*n:0"
    looped = ["-loop", "1", "-framerate", str(fps), "-i", picture, "-t", "2"]
    ffmpeg(*looped, "-vf", pan, "-pix_fmt", "yuv420p", path)
    picture.unlink()


def texture(size, seed):
    cells = (size[1] // 8, size[0] // 8)
    grain = np.random.default_rng(seed).integers(60, 200, cells, np.uint8)
    return cv2.resize(grain, size, interpolation=cv2.INTER_CUBIC)


def sliding_patch_clip(path):
    pictures_in = {}
    for name, size, seed in (
        ("back", (360, SOURCE_HEIGHT), 2),
        ("patch", (PATCH_WIDE, PATCH_HIGH), 3),
    ):
        pictures_in[name] = path.with_name(f"{name}.png")
        cv2.imwrite(str(pictures_in[name]), texture(size, seed))
    inputs = []
    for picture in pictures_in.values():
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", "2", "-i", picture]
    slide = f"overlay=x={PATCH_LEFT}+{PAN_PIXELS_A_FRAME}*n:y={PATCH_TOP}:eval=frame"
    ffmpeg(*inputs, "-filter_complex", slide, "-pix_fmt", "yuv420p", path)
    for picture in pictures_in.values():
        picture.unlink()


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        panning_clip(made / "a.mp4")
        photo = ["-f", "lavfi", "-i", "color=gray:s=360x640", "-frames:v", "1"]
        ffmpeg(*photo, made / "b.jpg")
        sliding_patch_clip(made / "c.mp4")
        panning_clip(made / "d.mp4", 2 * FPS)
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


def built_shot(shot, settings):
    use = {"effect": "magpie", "from": 0, "to": SECONDS, "settings": settings}
    pmag("build", json.dumps({"clips": [shot], "effects": []}))
    plain = pictures()
    pmag("build", json.dumps({"clips": [shot], "effects": [use]}))
    return places(pictures(), plain)[:STILL_FRAMES]


def assert_moves_across(found, pixels_a_frame):
    across = pixels_a_frame * np.arange(len(found))
    expected = found[0] + np.stack([across, np.zeros(len(found))], axis=1)
    assert np.abs(found - expected).max() <= 2


SHOWN_PAN = PAN_PIXELS_A_FRAME * HEIGHT / SOURCE_HEIGHT


@pytest.mark.parametrize(
    ("follow", "more", "moved"),
    [
        ("scene", {}, -2),
        ("here", {}, -2),
        ("none", {}, 0),
        ("scene", {"clip": "c004", "speed": 0.5}, -2),
        ("scene", {"reverse": True}, 2),
        ("scene", {"freeze": True}, 0),
    ],
    ids=["scene", "here", "none", "half", "reverse", "freeze"],
)
def test_it_stays_on_its_perch_as_the_camera_pans(folder, follow, more, moved):
    pmag("magpie", "--hide")
    shot = {"clip": "c001", "in": 0, "until": SECONDS, **more}
    found = built_shot(shot, BIRD | {"follow": follow})
    assert_moves_across(found, moved * SHOWN_PAN)


@pytest.mark.parametrize(("follow", "moved"), [("here", 1), ("scene", 0)])
def test_here_goes_with_what_moves_by_itself_and_scene_stays(folder, follow, moved):
    pmag("magpie", "--hide")
    middle = (PATCH_LEFT + PATCH_WIDE / 2) / 360
    on_the_patch = BIRD | {"x": middle, "y": 0.5, "size": 0.06, "follow": follow}
    found = built_shot({"clip": "c003", "in": 0, "until": SECONDS}, on_the_patch)
    assert_moves_across(found, moved * SHOWN_PAN)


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
    found = built_shot({"clip": "c002", "in": 0, "until": SECONDS}, BIRD)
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
        ({"does": "hop", "x": 0.2, "from_x": 0.8, "faces": "right"}, "goes left"),
    ],
)
def test_settings_that_contradict_each_other_are_refused(settings, says):
    with pytest.raises(ValueError, match=says):
        checked(**settings)


def canvas(cache):
    return effects.Canvas(WIDTH, HEIGHT, FPS, 0, 1, cache, 0, FPS, "effect")


def filters(settings, cache):
    use = effects.Use(effect="magpie", to=1, settings=settings, **{"from": 0})
    return effects.filters(use, canvas(cache))


def facing(settings, tmp_path):
    filters(settings, tmp_path)
    [made] = tmp_path.glob("magpie-*.mkv")
    raw = run_tool("ffmpeg", "-i", made, "-pix_fmt", "gray", "-f", "rawvideo")
    last = np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH)[-1]
    rows, columns = np.nonzero(last > 128)
    head = columns[rows < np.quantile(rows, 0.25)].mean()
    tail = columns[rows > np.quantile(rows, 0.75)].mean()
    return "right" if head > tail else "left"


@pytest.mark.parametrize(
    ("settings", "way"),
    [
        ({}, "right"),
        ({"faces": "left"}, "left"),
        ({"does": "hop", "x": 0.3, "from_x": 0.8}, "left"),
        ({"does": "hop", "x": 0.7, "from_x": 0.2}, "right"),
        ({"does": "hop", "faces": "left"}, "left"),
    ],
)
def test_it_faces_as_told_or_the_way_it_goes(settings, way, tmp_path):
    assert facing({"size": 0.3, "shadow": 0} | settings, tmp_path) == way


def test_the_shadow_is_its_own_dark_layer_whatever_the_colour(tmp_path):
    graph = filters({"colour": "white", "size": 0.3}, tmp_path)
    assert "lutrgb=r=12:g=14:b=20" in graph
    assert "lutrgb=r=255:g=255:b=255" in graph
    assert len(list(tmp_path.glob("magpie*.mkv"))) == 2


@pytest.mark.parametrize("settings", [{"shadow": 0}, {"does": "fly"}])
def test_without_a_shadow_there_is_one_layer(settings, tmp_path):
    filters(settings, tmp_path)
    assert len(list(tmp_path.glob("magpie*.mkv"))) == 1


SIZE = (400, 400)
PERCH = (200.0, 250.0)
SHARP = drawing.Look(0, 1, 0)


def perched(lean=0.0, flap=None, above=0.0):
    bird = Bird(*PERCH, lean, flap, above=above)
    return drawing.Frame((bird,), 1.0, False, drawing.STILL)


def covered(mask, frame, logo_point):
    body = drawing.placed_parts(frame.birds[0], frame)[-3 if frame.birds[0].flap else 0]
    x, y = np.array(logo_point) - drawing.silhouette().body[0] + body.points[0]
    return mask[round(y), round(x)]


def test_the_wing_slit_and_the_gap_over_the_belly_line_are_open():
    frame = perched()
    mask = drawing.picture(frame, SHARP, SIZE)
    slit, body, gap = (95, 95), (130, 40), (124, 115)
    assert covered(mask, frame, slit) == 0
    assert covered(mask, frame, body) == 255
    assert covered(mask, frame, gap) == 0


def test_the_slit_is_the_contour_inside_the_body():
    body, slit, _ = drawing.silhouette()
    outline = body.astype(np.float32)
    assert all(cv2.pointPolygonTest(outline, (x, y), False) >= 0 for x, y in slit)


def test_the_body_has_no_slit_in_flight_and_the_wing_rises():
    folded = drawing.picture(perched(), SHARP, SIZE)
    frame = perched(flap=1.0)
    flying = drawing.picture(frame, SHARP, SIZE)
    assert np.nonzero(flying)[0].min() < np.nonzero(folded)[0].min() - 40
    assert drawing.placed_parts(frame.birds[0], frame)[-1].value == 0


def test_the_sitting_bird_is_as_tall_as_its_size():
    rows = np.nonzero(drawing.picture(perched(), SHARP, SIZE) > 128)[0]
    assert np.ptp(rows) == pytest.approx(drawing.standing_height_units(), abs=2)


@pytest.mark.parametrize("lean", [-16, 0, 24, 58])
def test_it_rests_on_the_lowest_point_of_its_belly_line(lean):
    frame = perched(lean)
    belly_line = drawing.placed_parts(frame.birds[0], frame)[1]
    assert belly_line.points[:, 1].max() == pytest.approx(PERCH[1])


def test_opacity_thins_it():
    mask = drawing.picture(perched(), drawing.Look(0, 0.5, 0), SIZE)
    assert mask.max() == 128


START, END = (20.0, 100.0), (300.0, 200.0)
LASTS = 2.0


@pytest.mark.parametrize("does", ["sit", "hop", "peck", "land", "fly"])
def test_each_thing_it_does_ends_where_told_with_the_moving_ones_from_their_start(does):
    action = Action(does, START, END, 0.5, LASTS)
    first, last = bird_at(action, 0), bird_at(action, LASTS)
    moving = does in ("hop", "land", "fly")
    assert (first.x, first.y) == pytest.approx(START if moving else END)
    assert (last.x, last.y) == pytest.approx(END)
    assert 0 < arrival_seconds(action) <= LASTS
    assert last.on_the_ground == (does != "fly")
    assert last.above == pytest.approx(0)


@pytest.mark.parametrize("lasts", [1.0, 3.0])
def test_it_hops_three_times_with_pauses_and_is_then_still(lasts):
    action = Action("hop", START, END, 0.5, lasts)
    above = [bird_at(action, at).above for at in np.linspace(0, lasts, 600)]
    in_the_air = np.array(above) > 0.01
    assert np.count_nonzero(np.diff(in_the_air.astype(int)) == 1) == 3
    assert not in_the_air[-1]


@pytest.mark.parametrize("does", ["sit", "hop", "peck", "land", "fly"])
def test_its_drawing_stays_near_where_it_is(does):
    action = Action(does, (200.0, 200.0), (200.0, 200.0), 1.0, LASTS)
    for at in np.linspace(0, LASTS, 9):
        bird = bird_at(action, at)
        frame = drawing.Frame((bird,), 1.0, False, drawing.STILL)
        rows, columns = np.nonzero(drawing.picture(frame, SHARP, SIZE) > 128)
        assert bird.x - 200 < columns.min() < columns.max() < bird.x + 150
        assert bird.y - 200 < rows.min() < rows.max() < bird.y + 130


def test_a_recipe_leaves_the_magpie_behind_because_its_spot_was_the_old_clips():
    use = effects.Use(effect="magpie", to=1, settings={}, **{"from": 0})
    kept, [dropped] = recipe_apply._lay_effects([use], 90, 3, FPS)
    assert not kept
    assert "old clip" in dropped.why
