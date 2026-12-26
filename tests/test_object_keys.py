import json
import re
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, pmag, save_fake_cutouts, song_and_lengths
from typer.testing import CliRunner

from pocketmagpie.assemble import load_revision, revision_path
from pocketmagpie.cli import app
from pocketmagpie.cutouts import Of
from pocketmagpie.effects import check, find
from pocketmagpie.framing import TrackPoint
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library, scan
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.steady import Steady
from pocketmagpie.tools import run_tool

FPS = 30
SHAPE = (240, 320)
LONG_EDGE = 320
BOX_LEFT, BOX_STEP, BOX_WIDE, BOX_TOP, BOX_HIGH = 20, 3, 40, 100, 40
MOVER, SLOW_MOTION = "c001", "c003"


def mover(path, fps):
    inside_x = (
        f"between(X,{BOX_LEFT}+{BOX_STEP}*N,{BOX_LEFT + BOX_WIDE - 1}+{BOX_STEP}*N)"
    )
    inside_y = f"between(Y,{BOX_TOP},{BOX_TOP + BOX_HIGH - 1})"
    look = (
        f"color=s=320x240:r={fps}:d=3,format=gray,"
        f"geq=lum='if({inside_x}*{inside_y},255,40)'"
    )
    ffmpeg("-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", path)


def still(path, colour):
    ffmpeg(
        *("-f", "lavfi", "-i", f"color=c={colour}:s=320x240:r={FPS}:d=3"),
        *("-pix_fmt", "yuv420p", path),
    )


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        mover(made / "a_mover.mp4", FPS)
        still(made / "b_still.mp4", "blue")
        mover(made / "c_slow_motion.mp4", 2 * FPS)
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": LONG_EDGE}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
            song_and_lengths(folder)

    return shared_template("object-keys", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def edit(*shots):
    pmag("build", json.dumps({"clips": list(shots)}))


def shot(in_=0.5, until=1.5, clip=MOVER, **more):
    return {"clip": clip, "in": in_, "until": until, **more}


def mask(left, top, wide, high):
    height, width = SHAPE
    found = np.zeros(SHAPE, bool)
    found[
        max(top, 0) : min(top + high, height), max(left, 0) : min(left + wide, width)
    ] = True
    return found


def moving_box(frame):
    return mask(BOX_LEFT + BOX_STEP * frame, BOX_TOP, BOX_WIDE, BOX_HIGH)


def run(*arguments):
    return CliRunner().invoke(app, ["object-keys", *map(str, arguments), "--json"])


def refusal(*arguments):
    result = run(*arguments)
    assert result.exit_code != 0, result.stdout
    return result.output + result.stderr


def asked_range(shown):
    found = re.search(r"pmag cutouts (c\d+) --start (\S+) --end (\S+) --of", shown)
    assert found, shown
    return found[1], float(found[2]), float(found[3])


def save_cutouts(folder, clip, start, end, area):
    save_fake_cutouts(folder, clip, start, end, Of.things, None, SHAPE, area)


def keys_of(folder, *arguments, area=moving_box):
    missing = refusal(*arguments)
    save_cutouts(folder, *asked_range(missing), area)
    result = run(*arguments)
    assert result.exit_code == 0, result.output + result.stderr
    return json.loads(result.stdout)


def value_on(keys, frame, fps=FPS):
    times = [key["at"] for key in keys]
    return float(np.interp(frame / fps, times, [key["value"] for key in keys]))


# The box moves 3 source pixels a frame. A filled format enlarges that 2.4 times, and
# ffmpeg starts its crop on an even source pixel.
HALF_A_FRAME_OF_MOVEMENT, HALF_A_FRAME_FILLED = 0.006, 0.012


def seen_in_draft():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, LONG_EDGE, 180)

    def middle(frame):
        rows, columns = np.nonzero(frames[frame] > 160)
        return (columns.mean() + 0.5) / 180, (rows.mean() + 0.5) / LONG_EDGE

    return middle


def assert_keys_follow_the_render(
    found, frames, off=HALF_A_FRAME_OF_MOVEMENT, format="reels_vertical", fps=FPS
):
    middle = seen_in_draft()
    for frame in frames:
        x, y = middle(frame)
        keys = found["formats"][format]
        assert value_on(keys["x"], frame, fps) == pytest.approx(x, abs=off), frame
        assert value_on(keys["y"], frame, fps) == pytest.approx(y, abs=off), frame


EXACT = ("--smooth", 0, "--tolerance", 0.0005)


@pytest.mark.parametrize(
    "playing",
    [
        shot(),
        shot(speed=2, in_=0.2, until=1),
        shot(clip=SLOW_MOTION, speed=0.5),
        shot(
            clip=SLOW_MOTION,
            speed=[{"at": 0, "value": 0.5}, {"at": 1, "value": 2}],
            in_=0.1,
            until=1,
        ),
        shot(reverse=True),
        shot(freeze=True, until=1),
    ],
    ids=["plain", "twice", "half", "keyed", "reverse", "freeze"],
)
def test_the_keys_are_where_the_render_shows_the_object_in_a_fitted_format(
    folder, playing
):
    pmag("set", "framing.default_mode=fit")
    edit(playing)
    found = keys_of(folder, 1, *EXACT)
    assert_keys_follow_the_render(found, range(int(playing["until"] * FPS)))


def test_the_keys_are_where_the_render_shows_the_object_in_a_smaller_picture(folder):
    pmag("set", "framing.default_mode=fit", "framing.fit_scale=0.6")
    edit(shot())
    found = keys_of(folder, 1, *EXACT)
    assert_keys_follow_the_render(found, range(int(1.5 * FPS)))


def test_the_keys_are_where_the_render_shows_the_object_in_a_filled_format(folder):
    edit(shot())
    found = keys_of(folder, 1, *EXACT)
    assert_keys_follow_the_render(found, range(12, 27), HALF_A_FRAME_FILLED)
    [[start, end]] = found["formats"]["reels_vertical"]["outside"]
    assert start == 0
    assert 0 < end < 0.3


def test_a_second_shot_has_keys_in_reel_seconds(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot(clip="c002", in_=0, until=0.5), shot(in_=0.5, until=1.2))
    found = keys_of(folder, 2, *EXACT)
    assert found["from"] == 0.5
    assert found["formats"]["reels_vertical"]["x"][0]["at"] == 0.5
    assert_keys_follow_the_render(found, range(15, 36))


def one_format_at(folder, fps):
    path = folder.state / "folder.json"
    saved = json.loads(path.read_text())
    saved["presets"]["formats"] = {
        "odd": {
            "aspect": "9:16",
            "long_edge": LONG_EDGE,
            "fps": fps,
            "bitrate_mbps": 5,
            "max_upscale": 1.5,
        }
    }
    path.write_text(json.dumps(saved))
    pmag("set", "formats=odd")
    pmag("set", "framing.default_mode=fit")


def test_a_clip_that_shows_pictures_twice_is_warned_about_until_it_is_slowed(folder):
    edit(shot())
    assert "warning" not in keys_of(folder, 1)
    one_format_at(folder, 2 * FPS)
    edit(shot(in_=0.6))
    assert "speed of 0.95" in keys_of(folder, 1)["warning"]
    edit(shot(speed=0.95))
    assert "warning" not in keys_of(folder, 1)


def two_shots_meeting_at(seconds):
    return (
        shot(clip="c002", in_=0.5, until=seconds),
        shot(in_=0.7, until=seconds + 1),
    )


@pytest.mark.parametrize(("fps", "start"), [(24, 0.1), (25, 0.5), (25, 0.3)])
def test_build_takes_the_keys_of_a_format_with_its_own_frame_rate(folder, fps, start):
    one_format_at(folder, fps)
    shots = two_shots_meeting_at(start)
    edit(*shots)
    found = keys_of(folder, 2, *EXACT)
    keys = found["formats"]["odd"]
    for key in [*keys["x"], *keys["y"]]:
        assert found["from"] <= key["at"] <= found["to"]
    followed = {
        "effect": "shape",
        "from": found["from"],
        "to": found["to"],
        "settings": {"shape": "ellipse", "x": keys["x"], "y": keys["y"]},
    }
    pmag("build", json.dumps({"clips": shots, "effects": [followed]}))


def test_a_frozen_shot_has_the_keys_of_the_picture_that_its_format_holds(folder):
    one_format_at(folder, 10)
    edit(shot(in_=0.52, until=1, freeze=True))
    keys = keys_of(folder, 1, *EXACT)["formats"]["odd"]
    held_picture = 17
    middle = (BOX_LEFT + BOX_STEP * held_picture + BOX_WIDE / 2) / SHAPE[1]
    assert keys["x"][0]["value"] == pytest.approx(middle, abs=0.002)


def test_a_shot_frozen_at_the_end_of_a_fast_clip_shows_in_a_slow_format(folder):
    one_format_at(folder, 10)
    edit(shot(clip=SLOW_MOTION, in_=2.96, until=1, freeze=True))
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    sheet = cv2.imread(pmag("contact-sheet", "--grade")["file"], cv2.IMREAD_GRAYSCALE)
    without_the_labels = sheet[100:2000]
    assert len(raw) == 10 * 180 * LONG_EDGE
    dimmer_than_the_box = 160
    assert max(raw) < dimmer_than_the_box
    assert without_the_labels.max() < dimmer_than_the_box


def test_a_picture_to_hold_at_the_end_of_a_fast_clip_is_read_in_a_slow_format(folder):
    one_format_at(folder, 10)
    hold = {"hold": 2.96, "enlarge": 1.1}
    edit(shot(clip=SLOW_MOTION, in_=0.5, until=1, steady=hold))
    said = CliRunner().invoke(app, ["render", "--draft"]).stderr
    assert "ffmpeg read no picture" not in said
    assert "shows too little of what the camera sees at `hold`" in said


def test_a_shot_starts_on_the_frame_the_render_starts_it_on(folder):
    one_format_at(folder, 25)
    edit(*two_shots_meeting_at(0.3))
    found = keys_of(folder, 2, *EXACT)
    assert found["formats"]["odd"]["x"][0]["at"] == 0.3
    assert_keys_follow_the_render(found, range(7, 30), format="odd", fps=25)


def test_each_format_of_the_project_has_its_own_keys(folder):
    pmag("set", "formats=reels_vertical,landscape_1080")
    edit(shot())
    found = keys_of(folder, 1, *EXACT)
    assert set(found) == {
        "shot",
        "clip",
        "from",
        "to",
        "empty_share",
        "formats",
        "note",
    }
    assert set(found["formats"]) == {"reels_vertical", "landscape_1080"}
    for keys in found["formats"].values():
        assert set(keys) == {"x", "y", "outside"}
        assert [key["at"] for key in keys["x"]] == [key["at"] for key in keys["y"]]
    tall, wide = (found["formats"][n] for n in ("reels_vertical", "landscape_1080"))
    assert value_on(wide["x"], 15) == pytest.approx((40 + 3 * 30) / 320, abs=0.01)
    assert value_on(tall["x"], 15) != pytest.approx(value_on(wide["x"], 15), abs=0.05)
    assert found["empty_share"] == 0
    assert "own" in found["note"]
    assert "one format (pmag set formats=" in found["note"]


def test_the_keys_are_ones_the_effects_read(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    keys = keys_of(folder, 1)["formats"]["reels_vertical"]
    moved = {"x": keys["x"], "y": keys["y"]}
    check("shape", moved | {"shape": "ellipse"}, within=(0, 1.5, FPS))
    find("overlay").settings.model_validate(moved | {"picture": "logo"})
    check("path", moved | {"points": [[0, 0], [0.1, -0.1]]}, within=(0, 1.5, FPS))


def test_from_and_to_give_keys_and_ask_for_the_cut_out_of_that_part_only(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    assert asked_range(refusal(1, "--from", 0.5, "--to", 1)) == (MOVER, 1.0, 1.5)
    found = keys_of(folder, 1, "--from", 0.5, "--to", 1, *EXACT)
    times = [key["at"] for key in found["formats"]["reels_vertical"]["x"]]
    assert (times[0], times[-1]) == (0.5, round(29 / FPS, 6))


def curved(frame):
    across = int(140 + 80 * np.sin(frame / 5))
    down = int(100 + 60 * np.cos(frame / 7))
    return mask(across, down, 40, 40)


def test_thinned_keys_stay_within_the_tolerance_of_every_frame(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    every = keys_of(folder, 1, "--smooth", 0, "--tolerance", 0, area=curved)
    thinned = json.loads(run(1, "--smooth", 0, "--tolerance", 0.01).stdout)
    full, thin = (each["formats"]["reels_vertical"] for each in (every, thinned))
    assert 2 < len(thin["x"]) < len(full["x"]) / 2
    for frame in range(45):
        for axis in ("x", "y"):
            off = value_on(thin[axis], frame) - value_on(full[axis], frame)
            assert abs(off) <= 0.0101


def test_a_steady_move_needs_two_keys_and_smoothing_keeps_its_ends(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    keys = keys_of(folder, 1, "--smooth", 0.4)["formats"]["reels_vertical"]
    assert len(keys["x"]) == 2
    assert keys["x"][0]["value"] == pytest.approx((40 + 3 * 15) / 320, abs=0.002)
    assert keys["x"][-1]["value"] == pytest.approx((40 + 3 * 59) / 320, abs=0.002)


def test_frames_with_no_mask_are_filled_in_a_straight_line_and_ends_hold(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())

    def patchy(frame):
        return None if frame < 20 or 30 <= frame < 45 else moving_box(frame)

    found = keys_of(folder, 1, *EXACT, area=patchy)
    x = found["formats"]["reels_vertical"]["x"]
    at = lambda frame: (40 + 3 * frame) / 320
    assert value_on(x, 0) == pytest.approx(at(20), abs=0.003)
    assert value_on(x, 22) == pytest.approx(at(37), abs=0.003)
    assert found["empty_share"] == pytest.approx(20 / 45, abs=0.001)


@pytest.mark.parametrize(
    ("anchor", "dx", "dy"),
    [
        ("middle", 0, 0),
        ("top", 0, -20),
        ("bottom", 0, 20),
        ("left", -20, 0),
        ("right", 20, 0),
    ],
)
def test_the_anchor_is_a_point_of_the_objects_box(folder, anchor, dx, dy):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    found = keys_of(folder, 1, "--anchor", anchor, *EXACT)
    keys = found["formats"]["reels_vertical"]
    assert value_on(keys["x"], 15) == pytest.approx((130 + dx) / 320, abs=0.005)
    assert value_on(keys["y"], 15) == pytest.approx(
        0.5 + dy / 240 * 134 / 320, abs=0.005
    )


def test_the_anchor_is_taken_from_the_box_before_any_rounding(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())

    def narrow(frame):
        return mask(61, 100, 40, 40)

    found = keys_of(folder, 1, "--anchor", "left", *EXACT, area=narrow)
    x = found["formats"]["reels_vertical"]["x"]
    assert x[0]["value"] == round(61 / 320, 4)


def test_the_offset_is_added_to_every_key_and_a_point_can_leave_the_frame(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    plain = keys_of(folder, 1, *EXACT)["formats"]["reels_vertical"]
    moved = json.loads(run(1, "--offset", "0.7,-0.2", *EXACT).stdout)
    moved = moved["formats"]["reels_vertical"]
    assert value_on(moved["x"], 0) == pytest.approx(
        value_on(plain["x"], 0) + 0.7, 0.002
    )
    assert value_on(moved["y"], 0) == pytest.approx(
        value_on(plain["y"], 0) - 0.2, 0.002
    )
    assert value_on(moved["x"], 44) == pytest.approx(
        value_on(plain["x"], 44) + 0.7, 0.002
    )
    assert plain["outside"] == []
    [[start, end]] = moved["outside"]
    assert 0 < start < end == 1.5


@pytest.mark.parametrize(
    ("offset", "frame", "held"), [("1,0", 44, 1.5), ("-1,0", 0, -0.5)]
)
def test_keys_stop_where_a_shape_stops_taking_them(folder, offset, frame, held):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    found = keys_of(folder, 1, f"--offset={offset}", *EXACT)
    keys = found["formats"]["reels_vertical"]
    assert value_on(keys["x"], frame) == held
    check("shape", {"x": keys["x"]}, within=(0, 1.5, FPS))


def test_the_missing_cut_out_command_has_the_point_and_kind_asked_for(folder):
    edit(shot())
    shown = refusal(1, "--of", "people", "--at", "0.4,0.5")
    assert "pmag cutouts c001 --start 0.5 --end 2 --of people --at 0.4,0.5" in shown
    assert "Fix:" in shown
    assert "render" not in shown


def test_more_points_are_in_the_missing_cut_out_command(folder):
    edit(shot())
    more = ["--also", "0.4,0.6", "--without", "0.9,0.9"]
    shown = refusal(1, "--at", "0.4,0.5", *more)
    assert "--at 0.4,0.5 --also 0.4,0.6 --without 0.9,0.9" in " ".join(shown.split())


@pytest.mark.parametrize(
    ("good", "says"),
    [(None, "nobody has checked"), (False, "was judged bad: all of it")],
)
def test_no_keys_from_a_cut_out_that_is_not_judged_good(folder, good, says):
    edit(shot())
    wanted = asked_range(refusal(1))
    save_fake_cutouts(folder, *wanted, Of.things, None, SHAPE, moving_box, good=good)
    assert says in " ".join(refusal(1).split())


def test_the_printed_output_says_to_use_the_formats_own_keys(folder):
    pmag("set", "framing.default_mode=fit")
    edit(shot())
    save_cutouts(folder, *asked_range(refusal(1)), moving_box)
    result = CliRunner().invoke(app, ["object-keys", "1"])
    assert result.exit_code == 0, result.stderr
    assert "reels_vertical" in result.stdout
    assert "its own" in result.stdout
    assert '{"at": 0' in result.stdout


@pytest.mark.parametrize(
    ("arguments", "says"),
    [
        ((2,), "There is no clip 2. Choose from: 1 to 1"),
        ((0,), "There is no clip 0. Choose from: 1 to 1"),
        (("s999",), "valid integer"),
        ((1, "--from", 0.5, "--to", 3), "not inside"),
        ((1, "--from", 1, "--to", 1), "not inside"),
        ((1, "--offset", "1"), "--offset 1 is not"),
        ((1, "--at", "2,0"), "not a point"),
    ],
)
def test_what_is_not_in_the_edit_is_refused_with_its_fix(folder, arguments, says):
    edit(shot())
    shown = refusal(*arguments)
    assert says in " ".join(shown.split())
    if "no clip" not in says:
        assert "Fix:" in shown


def test_a_shot_with_moves_is_refused(folder):
    edit(shot(moves=[{"move": "frame", "settings": {"zoom": 1.2}}]))
    shown = refusal(1)
    assert "has moves" in shown
    assert "Fix:" in shown


def test_a_photo_is_refused(folder):
    edit(shot())
    [file] = [each for each in library(folder).files if each.clip == MOVER]
    path = folder.analysis / "library.json"
    saved = json.loads(path.read_bytes())
    for each in saved["files"]:
        if each["id"] == file.id:
            each["kind"] = "photo"
    path.write_text(json.dumps(saved))
    shown = refusal(1)
    assert "is a photo" in shown
    assert "Fix:" in shown


def change_the_saved_shot(folder, **changed):
    cut = load_revision(folder)
    cut.clips[0] = cut.clips[0].model_copy(update=changed)
    cut.save(revision_path(folder, cut))


def test_a_steadied_shot_is_refused(folder):
    edit(shot())
    change_the_saved_shot(folder, steady=Steady(smoothing=1, edges="zoom"))
    shown = refusal(1)
    assert "is steadied" in shown
    assert "Fix:" in shown


def followed_track(*lefts):
    return [
        TrackPoint(at=0.5 + number, box=(left, 0.2, 0.1, 0.5))
        for number, left in enumerate(lefts)
    ]


def test_a_shot_whose_crop_follows_its_subject_is_refused(folder):
    edit(shot())
    change_the_saved_shot(folder, track=followed_track(0.1, 0.5, 0.9))
    shown = refusal(1)
    assert "follows its subject in reels_vertical" in shown
    assert "framing.follow=false" in shown


def test_a_follow_that_never_moves_the_crop_only_places_it(folder):
    edit(shot())
    change_the_saved_shot(folder, track=followed_track(0.0, 0.0, 0.0))
    found = keys_of(folder, 1, *EXACT)
    assert_keys_follow_the_render(found, range(8), HALF_A_FRAME_FILLED)


def mover_inset(**more):
    whole = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}
    inset = {"clip": MOVER, "in": 0.5, "from": 0, "to": 1.5, "box": whole}
    return inset | {"window": True} | more


def edit_with_insets(*insets):
    pmag("build", json.dumps({"clips": [shot()], "insets": list(insets)}))


def test_the_keys_of_an_inset_are_those_of_a_shot_of_the_same_clip_and_times(folder):
    edit_with_insets(mover_inset())
    of_shot = keys_of(folder, 1, *EXACT)
    of_inset = json.loads(run(1, "--inset", *EXACT).stdout)
    assert of_inset.pop("inset") == 1
    assert of_shot.pop("shot") == 1
    assert of_inset == of_shot


@pytest.mark.parametrize(
    ("number", "says"),
    [(1, "Inset 1 is not a window"), (2, "There is no inset 2")],
)
def test_keys_of_an_inset_that_has_none_are_refused(folder, number, says):
    edit_with_insets(mover_inset(window=False))
    shown = " ".join(refusal(number, "--inset").split())
    assert says in shown
    assert "Fix: " in shown


def test_keys_of_a_moving_inset_say_that_it_is_the_inset(folder):
    edit_with_insets(mover_inset(steady={"smoothing": 1, "edges": "zoom"}))
    shown = " ".join(refusal(1, "--inset").split())
    assert "Inset 1 is steadied" in shown
