import json
import shutil
from itertools import pairwise
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import fails, ffmpeg, pmag, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie import effects, recipe_apply, vet
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.effects.magpie import Flights, planned
from pocketmagpie.layers import magpie as drawing
from pocketmagpie.layers import magpie_motion as motion
from pocketmagpie.layers.magpie_assets import Bird, bird
from pocketmagpie.presets import FORMATS_NEWER_THAN_SAVED_DRAFTS, config, presets
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_inputs
from pocketmagpie.scan import scan
from pocketmagpie.sheets import review_pack
from pocketmagpie.state import FolderSettings, UserError, fingerprint, open_folder
from pocketmagpie.tools import run_tool

FPS = 30
WIDTH, HEIGHT = 180, 320
SECONDS = 2
LONG, SHORT = 4, 1.6
SHAPES = {"9:16": (360, 640), "16:9": (640, 360)}
SIZES = 0.015, 0.3
PAN_PIXELS_A_FRAME = 2
SOURCE_HEIGHT = 640
MOST_UNITS_A_STEP = 6
SEEN = 127
SMALL = {
    "draft": {"long_edge": HEIGHT},
    "formats": {"reels_vertical": {"long_edge": HEIGHT, "max_upscale": 2}},
}


def plan_for(
    frame=(1080, 1920),
    size=0.06,
    perch=(0.5, 0.7),
    comes_from="right",
    leaves_to="left",
    seconds=LONG,
    seed=0,
    sits="looks",
    leaves="auto",
    perch_pixels_a_frame=0,
):
    width, height = frame
    at = (perch[0] * width, perch[1] * height)
    unit = size * height / drawing.beak_to_tail_tip_units()
    flights = Flights(at, unit, frame, comes_from, leaves_to)
    perches = [
        (at[0] + perch_pixels_a_frame * n, at[1]) for n in range(round(seconds * FPS))
    ]
    plan = planned(flights, leaves, sits, seed, seconds, FPS, perches)
    return plan, drawing.Place(at, unit, comes_from == "right")


def picture(plan, place, at, frame):
    poses = drawing.shutter_poses(plan, at)
    look = drawing.Look(0, 1)
    return drawing.picture(drawing.Frame(poses, drawing.STILL), place, look, frame)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("across", [0.03, 0.5, 0.97])
def test_it_enters_from_outside_on_the_named_side_and_leaves(shape, size, side, across):
    frame = SHAPES[shape]
    onward = {"left": "right", "right": "left"}[side]
    plan, place = plan_for(frame, size, (across, 0.7), side, onward)
    assert not picture(plan, place, 0, frame).any()
    times = np.arange(1, LONG * 240) / 240
    first = next(m for t in times if (m := picture(plan, place, t, frame)).any())
    edge = 0 if side == "left" else frame[0] - 1
    assert first[:, edge].any()
    assert plan.leaves_at is not None
    assert not picture(plan, place, LONG - 1 / FPS, frame).any()


LAKE = {"perch": (0.439, 0.841), "size": 0.065, "comes_from": "right"}
CLOCK = {"perch": (0.597, 0.502), "size": 0.062, "comes_from": "right"}
BRIDGE = {"perch": (0.413, 0.486), "size": 0.042, "comes_from": "left"}
LANDS_WITHIN, GONE_WITHIN = 0.75, 0.6


@pytest.mark.parametrize(
    ("spot", "seconds", "flies_out"),
    [(LAKE, 1.4, False), (CLOCK, 3, True), (BRIDGE, 2.1, True)],
    ids=["lake", "clock", "bridge"],
)
def test_it_lands_and_is_gone_as_quickly_as_in_the_approved_sample(
    spot, seconds, flies_out
):
    onward = {"left": "right", "right": "left"}[spot["comes_from"]]
    plan, _ = plan_for(seconds=seconds, leaves_to=onward, **spot)
    assert plan.approach.seconds <= LANDS_WITHIN
    assert (plan.departure is not None) == flies_out
    if plan.departure:
        assert plan.departure.seconds <= GONE_WITHIN
        assert plan.leaves_at - plan.approach.seconds >= motion.SITS_AT_LEAST - 1e-9


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("across", [0, 0.5, 1])
def test_any_perch_lands_in_1_2_s_and_leaves_in_2_1_s(shape, size, across):
    for side, onward in (("left", "right"), ("right", "left")):
        spot = (SHAPES[shape], size, (across, 0.5), side, onward)
        plan_for(*spot, seconds=1.2)
        plan, _ = plan_for(*spot, seconds=2.1, leaves="yes")
        assert plan.departure is not None


def test_only_the_far_part_of_a_long_flight_is_hurried():
    far, _ = plan_for((640, 360), 0.015, (0.97, 0.5), "left", "right")
    leg = far.approach
    unhurried = leg._replace(seconds=leg.curve_seconds)
    near = np.linspace(0, motion.STEADY_AT_THE_PERCH, 30)
    assert np.allclose(motion.flown(leg, near), motion.flown(unhurried, near))
    step = 1 / motion.STEPS_A_SECOND
    ahead, _ = motion.flown(leg, np.arange(0, leg.seconds, step))
    speed = np.diff(ahead) / step
    assert np.abs(np.diff(speed)).max() < 0.02 * speed.max()


def times_in_the_picture(plan, place, frame):
    seen = [
        picture(plan, place, at, frame).any()
        for at in np.arange(0, plan.seconds, 1 / FPS)
    ]
    return int(seen[0]) + sum(now and not before for before, now in pairwise(seen))


@pytest.mark.parametrize(
    ("x", "y", "size"),
    [
        (0.03, 0.05, 0.03),
        (0.3, 0.1, 0.06),
        (0.95, 0.05, 0.06),
        (0.7, 0.02, 0.03),
        (0.3, 0.05, 0.06),
    ],
)
def test_once_in_or_out_of_the_picture_at_the_top_it_stays_so(x, y, size):
    frame = SHAPES["9:16"]
    plan, place = plan_for(frame, size, (x, y), seconds=3)
    assert plan.departure is not None
    assert times_in_the_picture(plan, place, frame) == 1


def seconds_named(refusal):
    return float(str(refusal.value).split("at least ")[1].split(" s")[0])


def test_the_time_named_for_a_panning_shot_then_works():
    spot = {"perch": (0.05, 0.7), "leaves": "yes", "perch_pixels_a_frame": 6}
    with pytest.raises(UserError) as refusal:
        plan_for(seconds=1.4, **spot)
    plan_for(seconds=seconds_named(refusal), **spot)


def test_a_camera_pulling_back_neither_shrinks_the_flight_nor_keeps_it_in_view(
    tmp_path,
):
    perch = np.array([0.8 * WIDTH, 0.6 * HEIGHT])
    frames = SECONDS * 2 * FPS

    def pulled_back(frame):
        scale = 1 - 0.7 * frame / frames
        return np.array(
            [
                [scale, 0, (1 - scale) * perch[0]],
                [0, scale, (1 - scale) * perch[1]],
                [0, 0, 1],
            ]
        )

    settings = {"size": 0.1, "x": 0.8, "y": 0.6}
    seconds = SECONDS * 2
    still = layer_frames(tmp_path / "still", settings, seconds=seconds)
    zoomed = layer_frames(
        tmp_path / "zoomed", settings, seconds=seconds, scenery=lambda _: pulled_back
    )
    assert not zoomed[-1].any()
    assert np.array_equal(still, zoomed)


@pytest.mark.parametrize("sits", ["looks", "pecks"])
def test_the_feet_stay_on_the_perch_from_landing_to_take_off(sits):
    frame = (1080, 1920)
    plan, place = plan_for(frame, sits=sits)
    x, y = (round(n) for n in place.perch)
    lands, leaves = plan.approach.seconds, plan.leaves_at
    planted = bird().legs.stand
    for at in np.arange(lands, leaves, 1 / 240):
        pose = drawing.pose_at(plan, at)
        body = drawing.turned(pose.pitch, pose.roll, pose.yaw)
        for foot in drawing.legs_of(bird(), pose, body).feet:
            assert abs(foot[1] - planted) * place.pixels_per_unit < 1, at
            assert abs(foot[0]) == pytest.approx(bird().legs.apart, abs=0.01)
    for at in np.arange(lands + 0.05, leaves - 0.05, 0.1):
        on_it = picture(plan, place, at, frame)[y - 1 : y + 2, x - 8 : x + 9]
        assert on_it.max() > SEEN, at


def test_it_stays_in_a_short_effect_and_flies_out_of_a_long_one():
    assert plan_for(seconds=SHORT)[0].leaves_at is None
    assert plan_for(seconds=LONG)[0].leaves_at is not None
    assert plan_for(seconds=LONG, leaves="no")[0].leaves_at is None


@pytest.mark.parametrize(
    ("seconds", "leaves"), [(0.6, "auto"), (SHORT, "yes")], ids=["land", "leave"]
)
def test_too_short_is_refused_with_a_time_that_then_works(seconds, leaves):
    with pytest.raises(UserError) as refusal:
        plan_for(seconds=seconds, leaves=leaves)
    plan_for(seconds=seconds_named(refusal), leaves=leaves)


def layer_frames(cache, settings, fps=FPS, seconds=SECONDS, scenery=None):
    canvas = effects.Canvas(
        WIDTH, HEIGHT, fps, 0, seconds, cache, 0, seconds * fps, "effect"
    )._replace(scenery=scenery)
    use = effects.Use(effect="magpie", to=seconds, settings=settings, **{"from": 0})
    effects.filters(use, canvas)
    [made] = cache.glob("magpie-*.mkv")
    raw = run_tool("ffmpeg", "-i", made, "-pix_fmt", "gray", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, HEIGHT, WIDTH)


def test_the_same_second_shows_the_same_picture_at_24_30_and_60_fps(tmp_path):
    shared = 6
    made = [
        layer_frames(tmp_path / str(fps), {"size": 0.2}, fps)[:: fps // shared]
        for fps in (24, 30, 60)
    ]
    assert made[0].any()
    assert np.array_equal(made[0], made[1])
    assert np.array_equal(made[0], made[2])


def test_left_mirrors_right(tmp_path):
    settings = {"size": 0.2, "x": 0.3, "seed": 2}
    right = layer_frames(tmp_path / "right", settings)
    mirrored = settings | {"x": 0.7, "comes_from": "left"}
    left = layer_frames(tmp_path / "left", mirrored)
    apart = np.abs(right[:, :, ::-1].astype(int) - left) > 64
    assert right.any()
    assert apart.sum() < 0.03 * (right > SEEN).sum()


def test_the_seed_changes_the_drawing_and_the_same_seed_does_not(tmp_path):
    def drawn(seed, name):
        return layer_frames(tmp_path / name, {"size": 0.2, "seed": seed}).tobytes()

    assert drawn(1, "a") == drawn(1, "b")
    assert drawn(1, "c") != drawn(2, "d")


def every_step(plan):
    times = np.arange(0, plan.seconds, 1 / motion.STEPS_A_SECOND)
    return [drawing.pose_at(plan, at) for at in times]


def joints(pose):
    body = drawing.turned(pose.pitch, pose.roll, pose.yaw)
    feet = drawing.legs_of(bird(), pose, body).feet
    fillers_between_joints = 4
    shapes = drawing.outlines(pose._replace(legs=0))
    moving = [each for each in shapes if len(each) != fillers_between_joints]
    return np.concatenate([*moving, feet])


@pytest.mark.parametrize("leaves_to", ["left", "right"], ids=["onward", "back"])
@pytest.mark.parametrize("sits", ["looks", "pecks"])
def test_no_joint_jumps_and_the_tail_bends_no_further_than_its_limit(leaves_to, sits):
    plan, _ = plan_for(leaves_to=leaves_to, sits=sits, seed=5)
    poses = every_step(plan)
    before = joints(poses[0])
    for step, pose in enumerate(poses):
        now = joints(pose)
        assert np.abs(now - before).max() < MOST_UNITS_A_STEP, step
        before = now
        for part, (pitch, yaw) in enumerate(
            zip(pose.tail_pitch, pose.tail_yaw, strict=True)
        ):
            assert abs(pitch - pose.tail_pitch[0]) <= motion.TAIL_LIMIT_PITCH * part
            assert abs(yaw - pose.yaw) <= motion.TAIL_LIMIT_YAW * part


@pytest.mark.parametrize(
    "broken",
    [
        lambda data: data["head"].update(beak=[[0, 0]]),
        lambda data: data["body"][0].__setitem__(2, -1),
        lambda data: data["wing"]["folded"].pop(),
        lambda data: data["tail"]["width"].pop(),
        lambda data: data.update(crest=1),
    ],
    ids=["beak", "radius", "wing", "tail", "unknown"],
)
def test_a_broken_bird_is_refused(broken):
    data = bird().model_dump(mode="json")
    Bird.model_validate(data)
    broken(data)
    with pytest.raises(ValueError):
        Bird.model_validate(data)


PAN = f"crop=360:{SOURCE_HEIGHT}:{2 * PAN_PIXELS_A_FRAME}*n:0"
NEAR_GROUND_FROM = 596
FAR_BACKGROUND_PANS_SLOWER = (
    f"split[far][near];[far]crop=360:{SOURCE_HEIGHT}:{PAN_PIXELS_A_FRAME}*n:0[back];"
    f"[near]crop=360:{SOURCE_HEIGHT - NEAR_GROUND_FROM}:{2 * PAN_PIXELS_A_FRAME}*n:0"
    f"[front];[back][front]overlay=0:{NEAR_GROUND_FROM}"
)


def panning_clip(path, pan=PAN):
    seed = np.random.default_rng(1).integers(60, 200, (80, 100), np.uint8)
    size = (100 * 8, SOURCE_HEIGHT)
    texture = cv2.resize(seed, size, interpolation=cv2.INTER_CUBIC)
    picture = path.with_suffix(".png")
    cv2.imwrite(str(picture), texture)
    looped = ["-loop", "1", "-framerate", str(FPS), "-i", picture, "-t", "3"]
    ffmpeg(*looped, "-vf", pan, "-pix_fmt", "yuv420p", path)
    picture.unlink()


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        panning_clip(made / "a.mp4")
        photo = ["-f", "lavfi", "-i", "color=gray:s=360x640", "-frames:v", "1"]
        ffmpeg(*photo, made / "b.jpg")
        panning_clip(made / "c.mp4", FAR_BACKGROUND_PANS_SLOWER)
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


PERCHED = {"x": 0.8, "y": 0.6, "size": 0.2, "colour": "white", "leaves": "no"}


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
        exclude={
            "proxy": True,
            "graded_copy": True,
            "signoff": True,
            "magpie": True,
            "formats": FORMATS_NEWER_THAN_SAVED_DRAFTS,
        }
    )
    assert before["presets"] == fingerprint(without)


def test_the_switch_shows_it_and_leaves_it_out_without_a_rebuild(folder):
    build()
    plain = pictures()
    built = build(PERCHED)
    assert "Fix: pmag magpie --hide" in " ".join(built["warnings"])
    assert np.array_equal(pictures(), plain)
    assert "effects/magpie" not in inputs(folder)
    pmag("magpie", "--hide")
    assert "effects/magpie" in inputs(folder)
    changed = np.abs(pictures() - plain)
    assert changed.max() > 60
    assert changed[0].max() < 10


def where_it_is(with_it, without):
    found = []
    for one, other in zip(with_it, without, strict=True):
        rows, columns = np.nonzero((one - other)[..., 0] > 60)
        whole = len(rows) > 20 and columns.min() > 0 and columns.max() < WIDTH - 1
        found.append((columns.mean(), rows.mean()) if whole else None)
    return found


def built_shot(shot, settings):
    use = {"effect": "magpie", "from": 0, "to": SECONDS, "settings": settings}
    pmag("build", json.dumps({"clips": [shot], "effects": []}))
    plain = pictures()
    pmag("build", json.dumps({"clips": [shot], "effects": [use]}))
    return where_it_is(pictures(), plain)


@pytest.mark.parametrize(
    ("more", "y", "moved"),
    [
        ({}, 0.6, -2),
        ({"reverse": True}, 0.6, 2),
        ({"freeze": True}, 0.6, 0),
        ({"clip": "c003"}, NEAR_GROUND_FROM / SOURCE_HEIGHT, -2),
    ],
    ids=["panning", "reverse", "freeze", "low perch, slower background"],
)
def test_its_perch_moves_with_the_picture(folder, more, y, moved):
    pmag("magpie", "--hide")
    shot = {"clip": "c001", "in": 0, "until": SECONDS, **more}
    x = 0.3 if moved > 0 else 0.8
    settings = PERCHED | {"x": x, "y": y, "comes_from": "left"}
    followed = built_shot(shot, settings)
    on_screen = built_shot(shot, settings | {"follow": "none"})
    landed = 40
    apart = [
        (frame, np.subtract(one, other))
        for frame, (one, other) in enumerate(zip(followed, on_screen, strict=True))
        if frame >= landed and one is not None and other is not None
    ]
    assert len(apart) > 5
    for frame, (across, down) in apart:
        assert abs(across - moved * frame) <= 3, frame
        assert abs(down) <= 1.5, frame


def test_one_too_short_to_land_is_refused_by_a_render(folder):
    pmag("magpie", "--hide")
    build(PERCHED, seconds=0.2)
    assert "Fix: give it at least" in fails("render", "--draft")


def test_a_second_one_is_warned_about(folder):
    pmag("magpie", "--hide")
    [warning] = build(PERCHED, PERCHED | {"x": 0.3}, dry_run=True)["warnings"]
    assert "one is enough" in warning


def test_one_that_follows_stays_inside_its_shot_and_one_that_does_not_need_not(folder):
    pmag("magpie", "--hide")
    shots = [
        {"clip": "c001", "in": 0, "until": 1},
        {"clip": "c001", "in": 1, "until": 2},
    ]
    use = {"effect": "magpie", "from": 0.25, "to": 1.75, "settings": PERCHED}
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))
    assert "the magpie stays on one shot" in fails("render", "--draft")
    use["settings"] = PERCHED | {"follow": "none"}
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))
    pictures()


def test_a_switched_off_one_is_not_a_moment_of_the_review(folder):
    use = {"effect": "magpie", "from": 0.5, "to": 1.9, "settings": PERCHED}
    clips = [{"clip": "c001", "in": 0, "until": SECONDS}]
    pmag("build", json.dumps({"clips": clips, "effects": [use]}))
    off = review_pack(folder, [])
    pmag("magpie", "--hide")
    on = review_pack(folder, [])
    assert len(on.moments_sheet.times) == len(off.moments_sheet.times) + 1


def test_switching_it_on_drops_the_verdict_on_what_shares_the_screen(folder):
    ring = {"shape": "ellipse", "x": 0.4, "y": 0.4, "width": 0.2, "height": 0.2}
    text = {"effect": "shape", "from": 0.5, "to": 1.5, "settings": ring}
    bird_too = {"effect": "magpie", "from": 0, "to": SECONDS, "settings": PERCHED}
    clips = [{"clip": "c001", "in": 0, "until": SECONDS}]
    pmag("build", json.dumps({"clips": clips, "effects": [text, bird_too]}))

    def of_the_ring():
        [found] = [
            each.fingerprint
            for each in vet.vetted(folder)
            if each.place.removable == ("effects", 0)
        ]
        return found

    off = of_the_ring()
    pmag("magpie", "--hide")
    assert of_the_ring() != off


def recorded_presets(folder):
    pmag("render", "--draft")
    recipes = sorted(
        (folder.state / "recipes").glob("*.json"), key=lambda each: each.stat().st_mtime
    )
    return json.loads(recipes[-1].read_text())["presets"]


def test_a_recipe_records_that_the_magpie_was_on_only_when_it_showed(folder):
    build(PERCHED)
    assert "magpie" not in recorded_presets(folder)
    pmag("magpie", "--hide")
    assert recorded_presets(folder)["magpie"] == {"hidden_in_videos": True}
    build()
    assert "magpie" not in recorded_presets(folder)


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
    build(PERCHED)
    placed = {"from": 0, "to": SECONDS, "shot": 1, "x": 0.8, "y": 0.6}
    assert command()["placed"] == [placed]


def test_a_recipe_leaves_the_magpie_behind_because_its_spot_was_the_old_clips():
    use = effects.Use(effect="magpie", to=1, settings={}, **{"from": 0})
    kept, [dropped] = recipe_apply._lay_effects([use], 90, 3, FPS)
    assert not kept
    assert "old clip" in dropped.why
