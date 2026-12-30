import json
import re
import shutil
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from helpers import (
    fails,
    ffmpeg,
    pmag,
    prepare_two_shots,
    save_fake_cutouts,
    stand_in_words,
)
from typer.testing import CliRunner

from pocketmagpie import render
from pocketmagpie.assemble import _seconds, load_revision
from pocketmagpie.cli import app
from pocketmagpie.cutouts import (
    Of,
    Target,
    frame_range,
    rounded,
    save_no_subject,
    saved_cutouts,
)
from pocketmagpie.effects.base import Mask, drawn_matte
from pocketmagpie.mattes.subject import _clip_range
from pocketmagpie.project import Framing
from pocketmagpie.proxies import clips, make_proxies, proxy_fps
from pocketmagpie.scan import scan
from pocketmagpie.state import (
    FolderSettings,
    UserError,
    fingerprint,
    open_folder,
)
from pocketmagpie.timing import FollowPoint
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions.base import Source, Window

COLOURS = {"a_red": "red", "b_blue": "blue", "c_green": "green"}
FPS = 30
LONG_EDGE = 320
STEP = 8
WHOLE = {"x": 0.5, "y": 0.5, "width": 1, "height": 1}


def solid(path, colour):
    ffmpeg(
        *("-f", "lavfi", "-i", f"color=c={colour}:s=320x240:r={FPS}:d=3"),
        *("-pix_fmt", "yuv420p", path),
    )


def ramp(path):
    look = f"color=s=320x240:r={FPS}:d=3,format=gray,geq=lum='20+N'"
    ffmpeg("-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", path)


def gradient(path):
    look = (
        f"color=s=320x240:r={FPS}:d=3,format=gray,geq=lum='128+100*sin(X/4)*cos(Y/5)'"
    )
    ffmpeg("-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", path)


def steps(path):
    look = f"color=s=320x240:r={FPS}:d=3,format=gray,geq=lum='min(20+{STEP}*N,250)'"
    ffmpeg("-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", path)


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        for name, colour in COLOURS.items():
            solid(made / f"{name}.mp4", colour)
        ramp(made / "d_ramp.mp4")
        gradient(made / "e_gradient.mp4")
        steps(made / "f_steps.mp4")
        folder = open_folder(made)
        scan(folder)
        FolderSettings(presets={"draft": {"long_edge": LONG_EDGE}}).save(
            folder.state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)
            prepare_two_shots(made)

    return shared_template("insets", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


RED, BLUE, GREEN, RAMP = "c001", "c002", "c003", "c004"
GRADIENT, STEPS = "c005", "c006"


def shots(*insets, then=None):
    first = {"clip": RED, "in": 1, "until": 0.5}
    if then:
        first["then"] = then
    return {
        "clips": [first, {"clip": BLUE, "in": 0.5, "until": 1.1}],
        "insets": list(insets),
    }


def box(x, y, width, height, **more):
    return {"x": x, "y": y, "width": width, "height": height, **more}


def draft_frames():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    width, height = 180, LONG_EDGE
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)


def named_colour(pixel):
    level = np.asarray(pixel, int)
    strongest = int(level.argmax())
    if level[strongest] < 100 or sorted(level)[-2] > 80:
        return "other"
    return ["red", "green", "blue"][strongest]


def seen(frames, number, x, y):
    height, width = frames.shape[1:3]
    return named_colour(frames[number, int(y * height), int(x * width)])


def test_side_by_side_top_and_bottom_and_picture_in_picture_fill_their_boxes(folder):
    pmag(
        "build",
        json.dumps(
            shots(
                {
                    "clip": GREEN,
                    "in": 0,
                    "from": 0.2,
                    "to": 0.8,
                    "box": box(0.25, 0.5, 0.5, 1),
                },
            )
        ),
    )
    frames = draft_frames()
    assert len(frames) == 33
    for number in (0, 5, 24, 32):
        assert seen(frames, number, 0.25, 0.5) == ("red", "blue")[number > 14]
    assert [seen(frames, n, 0.25, 0.5) for n in (6, 12, 20, 23)] == ["green"] * 4
    assert [seen(frames, n, 0.75, 0.5) for n in (6, 12, 20)] == ["red", "red", "blue"]

    top_and_bottom = shots(
        {"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": box(0.5, 0.25, 1, 0.5)},
        {"clip": RAMP, "in": 0, "from": 0.2, "to": 0.8, "box": box(0.5, 0.75, 1, 0.5)},
    )
    pmag("build", json.dumps(top_and_bottom))
    frames = draft_frames()
    assert seen(frames, 12, 0.5, 0.2) == "green"
    assert frames[12, int(0.75 * LONG_EDGE), 90].std() < 5
    assert 20 < frames[12, int(0.75 * LONG_EDGE), 90].mean() < 120

    small = box(0.8, 0.2, 0.3, 0.2)
    pmag(
        "build",
        json.dumps(
            shots({"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": small})
        ),
    )
    frames = draft_frames()
    assert seen(frames, 12, 0.8, 0.2) == "green"
    assert seen(frames, 12, 0.5, 0.5) == "red"
    assert seen(frames, 12, 0.8, 0.45) == "red"


def test_a_box_is_a_part_of_the_frame_at_any_size(folder):
    plan = shots(
        {"clip": GREEN, "in": 0, "from": 0, "to": 0.5, "box": box(0.25, 0.5, 0.5, 1)}
    )
    pmag("build", json.dumps(plan))
    FolderSettings(presets={"draft": {"long_edge": 480}}).save(
        folder.state / "folder.json"
    )
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 480, 270, 3)
    assert named_colour(frames[5, 240, 67]) == "green"
    assert named_colour(frames[5, 240, 202]) == "red"
    left_edge = [named_colour(frames[5, 240, x]) for x in (130, 140)]
    assert left_edge == ["green", "red"]


def test_one_inset_can_stop_while_another_plays_and_follow_carries_on(folder):
    play = {
        "clip": RAMP,
        "in": 0.5,
        "from": 0.1,
        "to": 0.5,
        "box": box(0.25, 0.5, 0.5, 1),
    }
    pause = {
        "clip": RAMP,
        "in": "follow",
        "freeze": True,
        "from": 0.5,
        "to": 0.9,
        "box": box(0.25, 0.5, 0.5, 1),
    }
    keeps_going = {
        "clip": RAMP,
        "in": 2,
        "from": 0.1,
        "to": 0.9,
        "box": box(0.75, 0.5, 0.5, 1),
    }
    built = pmag("build", json.dumps(shots(play, pause, keeps_going)))
    assert built["insets"] == 3
    frames = draft_frames()
    left = frames[:, 100:220, 20:70].mean(axis=(1, 2, 3))
    right = frames[:, 100:220, 110:160].mean(axis=(1, 2, 3))
    assert left[4] < left[8] < left[13]
    held = left[16:26]
    assert held.max() - held.min() < 2
    assert held.mean() == pytest.approx(left[14], abs=8)
    assert right[5] < right[15] < right[25]
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)["insets"]
    assert [each["out"] for each in printed] == pytest.approx([0.9, 0.9, 2.8])
    assert printed[1]["in"] == pytest.approx(0.9)


def test_insets_cross_a_cut_and_the_window_of_a_transition(folder):
    mix = {"transition": "mix", "length": 0.4}
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.9,
        "box": box(0.25, 0.5, 0.5, 1),
    }
    pmag("build", json.dumps(shots(inset, then=mix)))
    frames = draft_frames()
    assert [seen(frames, n, 0.25, 0.5) for n in range(6, 27)] == ["green"] * 21
    assert seen(frames, 20, 0.75, 0.5) in ("other", "blue", "red")
    assert seen(frames, 4, 0.25, 0.5) == "red"
    assert seen(frames, 28, 0.25, 0.5) == "blue"


def test_every_inset_frame_lands_on_its_own_reel_frame_across_a_cut(folder):
    first, last = 6, 27
    inset = {
        "clip": STEPS,
        "in": 0,
        "from": first / FPS,
        "to": (last + 1) / FPS,
        "box": box(0.5, 0.5, 1, 1),
    }
    pmag("build", json.dumps(shots(inset)))
    level = draft_frames()[:, 100:220, 20:160].mean(axis=(1, 2, 3))
    shown = [round((level[n] - 20) / STEP) for n in range(first, last + 1)]
    assert shown == list(range(last - first + 1))


def test_an_inset_remakes_only_the_shots_under_it(folder):
    def made():
        return {path.name for path in (folder.state / "cache/segments").glob("*.mp4")}

    pmag("build", json.dumps(shots()))
    pmag("render", "--draft")
    plain = made()
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.6,
        "to": 0.9,
        "box": box(0.25, 0.5, 0.5, 1),
    }
    pmag("build", json.dumps(shots(inset)))
    pmag("render", "--draft")
    after = made()
    assert len(after - plain) == 1
    pmag("render", "--draft")
    assert made() == after
    moved = inset | {"in": 1}
    pmag("build", json.dumps(shots(moved)))
    pmag("render", "--draft")
    assert len(made() - after) == 1


@pytest.fixture
def faded_in(folder):
    inset = {
        "clip": GREEN,
        "in": 0.5,
        "from": 0.2,
        "to": 0.8,
        "speed": 2,
        "box": box(
            0.5,
            0.5,
            0.5,
            0.5,
            opacity=[{"at": 0.2, "value": 0}, {"at": 0.4, "value": 1}],
        ),
    }
    return pmag("build", json.dumps(shots(inset)))


def test_the_printed_edit_shows_where_each_inset_ends_in_its_clip(faded_in):
    [shown] = json.loads(CliRunner().invoke(app, ["build"]).stdout)["insets"]
    assert shown["out"] == pytest.approx(1.7)


def test_the_printed_edit_builds_again_to_the_same_revision(faded_in):
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert pmag("build", printed)["revision"] == faded_in["revision"]


def test_insets_stay_until_an_empty_list_removes_them(folder, faded_in):
    kept = pmag("build", json.dumps({"effects": []}))
    assert load_revision(folder).insets and kept["insets"] == 1
    removed = pmag("build", json.dumps({"insets": []}))
    assert removed["insets"] == 0
    assert load_revision(folder).insets == []


def test_a_window_lines_up_with_the_shot_in_a_fit_format_with_black_over_the_bars(
    folder,
):
    over_the_top_bar = (0.27, 0.53, 0.42, 0.78)
    pmag("set", "framing.default_mode=fit")
    pmag("build", json.dumps({"clips": [{"clip": GRADIENT, "in": 0, "until": 1}]}))
    alone = box_pixels(draft_frames(), over_the_top_bar)
    pmag("build", json.dumps(window_shot(GRADIENT, box(0.6, 0.4, 0.4, 0.3))))
    windowed = box_pixels(draft_frames(), over_the_top_bar)
    assert np.abs(windowed - alone).max() <= 3
    assert alone[0].max() == 0


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        ({"clip": GREEN, "in": 2.5, "to": 0.9}, "0.20 s of footage is missing"),
        (
            {
                "clip": GREEN,
                "in": 0,
                "sound": -6,
                "speed": [{"at": 0.2, "value": 1}, {"at": 0.5, "value": 2}],
            },
            "sound is not allowed with keyed speed",
        ),
        ({"clip": GREEN, "in": 0, "clean": 6}, "clean needs sound"),
        ({"clip": GREEN, "in": 0, "low_cut": 120}, "low_cut needs sound"),
        ({"clip": GREEN, "in": 0, "voices": "out"}, "voices needs sound"),
        (
            {"clip": GREEN, "in": 0, "freeze": True, "reverse": True},
            "freeze and reverse can't be used together",
        ),
        ({"clip": GREEN, "in": "follow"}, "in follow needs an inset before it"),
        ({"clip": GREEN, "in": 0, "freeze": True, "speed": 2}, "speed is not allowed"),
        ({"clip": "c099", "in": 0}, "isn't one of"),
        (
            {
                "clip": GREEN,
                "in": 0,
                "speed": [{"at": 0.1, "value": 1}, {"at": 0.5, "value": 2}],
            },
            "speed key 1 (at 0.1) is outside the inset",
        ),
    ],
)
def test_an_inset_that_cannot_be_made_is_refused_with_the_reason(folder, changes, says):
    inset = {"from": 0.2, "to": 0.8, "box": box(0.5, 0.5, 0.5, 0.5)} | changes
    result = CliRunner().invoke(app, ["build", json.dumps(shots(inset))])
    assert result.exit_code != 0
    assert says in result.output + result.stderr


def test_a_seventh_inset_at_the_same_time_is_refused(folder):
    each = [
        {
            "clip": GREEN,
            "in": 0,
            "from": 0.05 * n,
            "to": 0.05 * n + 0.5,
            "box": box(0.5, 0.5, 0.3, 0.3),
        }
        for n in range(7)
    ]
    result = CliRunner().invoke(app, ["build", json.dumps(shots(*each))])
    assert result.exit_code != 0
    assert "only 6 can be at once" in result.output + result.stderr
    pmag("build", json.dumps(shots(*each[:6])))


def test_shots_and_windows_without_insets_keep_the_segments_they_always_had(
    folder, monkeypatch
):
    calls = []
    call = ContextVar("call")
    make, fed = render._make_segment, render._make_fed_segment

    def spy(folder, made, sources, options, timeout):
        call.get().extend((made, sources, options))
        return make(folder, made, sources, options, timeout)

    def spy_fed(folder, found, options, versions, final, timeout, make=None):
        call.set([versions])
        calls.append(call.get())
        return fed(folder, found, options, versions, final, timeout, make)

    def old_name(versions, sources, options):
        named = [item for path, start, _ in sources for item in (path.name, start)]
        if len(sources) > 1:
            return fingerprint([named, options, versions]).removeprefix("b2:")
        return fingerprint(
            [*named, options, *([versions] if versions else [])]
        ).removeprefix("b2:")

    monkeypatch.setattr(render, "_make_segment", spy)
    monkeypatch.setattr(render, "_make_fed_segment", spy_fed)
    pmag("build", json.dumps(shots()))
    pmag("render", "--draft")
    pmag("build", json.dumps(shots(then={"transition": "mix", "length": 0.4})))
    pmag("render", "--draft")
    assert len(calls) == 5
    for versions, made, sources, options in calls:
        assert made == old_name(versions, sources, options)


def test_two_half_width_boxes_leave_no_seam_where_half_the_width_is_odd(folder):
    FolderSettings(presets={"draft": {"long_edge": 316}}).save(
        folder.state / "folder.json"
    )
    halves = [
        {"clip": GREEN, "in": 0, "from": 0.1, "to": 0.4, "box": box(x, 0.5, 0.5, 1)}
        for x in (0.25, 0.75)
    ]
    pmag("build", json.dumps(shots(*halves)))
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    frames = np.frombuffer(raw, np.uint8).reshape(-1, 316, 178, 3)
    red = (frames[8, :, :, 0] > 100) & (frames[8, :, :, 1] < 80)
    assert not red.any()


@pytest.mark.parametrize("second", [1.0, 2.0])
def test_a_frozen_inset_on_a_whole_second_still_finds_its_second_of_analysis(second):
    found = {"c001": ["zero", "one", "two", "three"]}
    frozen = SimpleNamespace(file="c001", in_=second, out=second, freeze=True)
    assert _seconds(found, frozen) == [found["c001"][int(second)]]


def test_a_reversed_inset_plays_backwards_and_follow_resumes_at_in(
    folder,
):
    wide = box(0.5, 0.5, 1, 1)
    back = {
        "clip": RAMP,
        "in": 0.5,
        "from": 0.1,
        "to": 0.9,
        "reverse": True,
        "box": wide,
    }
    on = {"clip": RAMP, "in": "follow", "from": 0.9, "to": 1.1, "box": wide}
    pmag("build", json.dumps(shots(back, on)))
    frames = draft_frames()
    level = frames[:, 100:220, 20:160].mean(axis=(1, 2, 3))
    assert level[3] == pytest.approx(20 + 0.5 * FPS + 23, abs=3)
    assert level[3] > level[10] > level[26]
    assert level[26] == pytest.approx(20 + 0.5 * FPS, abs=3)
    assert level[28] == pytest.approx(20 + 0.5 * FPS, abs=4)
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)["insets"]
    assert printed[0]["reverse"] is True
    assert "reverse" not in printed[1]


def test_a_reversed_inset_over_a_long_shot_is_made_in_pieces(folder):
    wide = box(0.5, 0.5, 1, 1)
    back = {"clip": RAMP, "in": 0, "from": 0, "to": 2.5, "reverse": True, "box": wide}
    long = {"clips": [{"clip": RAMP, "in": 0, "until": 3}], "insets": [back]}
    pmag("build", json.dumps(long))
    level = draft_frames()[:, 100:220, 20:160].mean(axis=(1, 2, 3))
    assert level[0] == pytest.approx(20 + 74, abs=3)
    assert level[60] == pytest.approx(20 + 14, abs=3)
    made = list((folder.state / "cache/segments").glob("*.mp4"))
    assert len(made) == -(-90 // render.REVERSED_PIECE_FRAMES)


def matted(matte, **more):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.6, 0.6),
    }
    return shots(inset | {"matte": matte} | more)


def test_a_wipe_matte_opens_the_inset_from_one_side_and_invert_flips_it(folder):
    pmag("build", json.dumps(matted({"matte": "wipe"})))
    frames = draft_frames()
    assert [seen(frames, 13, x, 0.5) for x in (0.25, 0.75)] == ["green", "red"]
    assert [seen(frames, 23, x, 0.5) for x in (0.25, 0.75)] == ["green", "green"]
    pmag("build", json.dumps(matted({"matte": "wipe", "invert": True})))
    frames = draft_frames()
    assert [seen(frames, 13, x, 0.5) for x in (0.25, 0.75)] == ["red", "green"]


def test_a_soft_matte_blends_the_inset_into_the_shot_across_a_part_of_its_box(folder):
    def blended_columns():
        row = draft_frames()[15, int(0.5 * LONG_EDGE), 36:144].astype(int)
        green_share = row[:, 1] / np.maximum(row[:, 1] + row[:, 2], 1)
        return int(((green_share > 0.2) & (green_share < 0.8)).sum())

    pmag("build", json.dumps(matted({"matte": "wipe"})))
    hard = blended_columns()
    pmag("build", json.dumps(matted({"matte": "wipe", "soft": 0.2})))
    assert hard <= 4
    assert 15 <= blended_columns() <= 40


def test_a_shape_matte_makes_an_iris_that_leaves_the_corners_to_the_shot(folder):
    pmag("build", json.dumps(matted({"matte": "shape"})))
    frames = draft_frames()
    assert seen(frames, 15, 0.5, 0.5) == "green"
    assert seen(frames, 15, 0.22, 0.21) == "blue"
    assert seen(frames, 23, 0.22, 0.21) == "green"


def test_an_inset_in_words_that_grow_ends_as_the_plain_clip(folder, drawn, monkeypatch):
    stand_in_words(monkeypatch, (0.2, 0.15, 0.25, 0.6))
    words = {"words": "GO", "font": "DejaVu Sans", "size": 0.3, "grow": True}
    pmag("build", json.dumps(matted({"matte": "text", "settings": words})))
    frames = draft_frames()
    assert seen(frames, 6, 0.7, 0.5) == "red"
    pmag("build", json.dumps(matted(None)))
    assert np.abs(frames[23].astype(int) - draft_frames()[23]).max() <= 3


def window_shot(clip, placed=None):
    return {
        "clips": [{"clip": GRADIENT, "in": 0, "until": 1}],
        "insets": [
            {
                "clip": clip,
                "in": 0,
                "from": 0.2,
                "to": 0.8,
                "window": True,
                "box": placed or box(0.45, 0.45, 0.25, 0.25),
            }
        ],
    }


def box_pixels(frames, region=(0.36, 0.54, 0.36, 0.54)):
    height, width = frames.shape[1:3]
    top, bottom, left, right = region
    return frames[
        12,
        int(top * height) : int(bottom * height),
        int(left * width) : int(right * width),
    ].astype(int)


def test_a_window_shows_the_shot_through_its_box_only_for_the_same_clip(folder):
    pmag("build", json.dumps({"clips": [{"clip": GRADIENT, "in": 0, "until": 1}]}))
    alone = box_pixels(draft_frames())
    pmag("build", json.dumps(window_shot(GRADIENT)))
    assert np.abs(box_pixels(draft_frames()) - alone).max() <= 3
    pmag("build", json.dumps(window_shot(RED)))
    assert np.abs(box_pixels(draft_frames()) - alone).max() > 40


@pytest.mark.parametrize(
    ("changes", "says"),
    [
        (
            {
                "box": box(0.5, 0.5, 0.4, 0.4)
                | {"x": [{"at": 0.2, "value": 0.4}, {"at": 0.8, "value": 0.6}]}
            },
            "x is not allowed with window",
        ),
        (
            {
                "box": box(0.5, 0.5, 0.4, 0.4)
                | {"scale": [{"at": 0.2, "value": 1}, {"at": 0.8, "value": 2}]}
            },
            "scale is not allowed with window",
        ),
        ({"box": box(0.9, 0.5, 0.4, 0.4)}, "reaches outside the frame"),
    ],
)
def test_a_window_that_cannot_stay_in_place_is_refused_with_its_fix(
    folder, changes, says
):
    plan = window_shot(GRADIENT)
    plan["insets"][0] |= changes
    result = CliRunner().invoke(app, ["build", json.dumps(plan)])
    assert result.exit_code != 0
    assert says in result.output + result.stderr
    assert "Fix:" in result.output + result.stderr


def test_an_inset_without_matte_or_window_keeps_its_fingerprint(folder):
    plain = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
    }
    pmag("build", json.dumps(shots(plain)))
    [saved] = load_revision(folder).fingerprinted()["insets"]
    assert "matte" not in saved
    assert "window" not in saved
    assert "fill" not in saved
    assert "grade" not in saved
    printed = json.loads(CliRunner().invoke(app, ["build"]).stdout)["insets"][0]
    assert "matte" not in printed
    assert "window" not in printed
    assert "fill" not in printed
    assert "grade" not in printed


def test_the_printed_edit_keeps_the_fill(folder):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
        "fill": "#0000ff",
    }
    built = pmag("build", json.dumps(shots(inset)))
    printed = CliRunner().invoke(app, ["build"]).stdout
    [shown] = json.loads(printed)["insets"]
    assert shown["fill"] == "#0000ff"
    assert pmag("build", printed)["revision"] == built["revision"]


def test_a_graded_inset_changes_only_its_own_picture(folder):
    grey = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.25, 0.5, 0.5, 1),
        "grade": {"saturation": -1},
    }
    coloured = {**grey, "box": box(0.75, 0.75, 0.5, 0.5), "grade": {}}
    pmag("build", json.dumps(shots(grey, coloured)))
    frames = draft_frames()
    height, width = frames.shape[1:3]
    left = frames[12, height // 2, width // 4].astype(int)
    assert np.ptp(left) <= 4
    assert left.min() > 40
    assert seen(frames, 12, 0.75, 0.75) == "green"
    assert seen(frames, 12, 0.75, 0.25) == "red"


def test_the_reel_grade_comes_on_top_of_the_grade_of_an_inset(folder):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
        "grade": {"exposure": -1},
    }

    def middle():
        frame = draft_frames()[12]
        return int(frame[frame.shape[0] // 2, frame.shape[1] // 2].max())

    pmag("build", json.dumps(shots(inset)))
    once = middle()
    pmag("edit", "grade", "--exposure", "-1")
    assert middle() < once - 20


def test_the_printed_edit_keeps_the_grade_of_an_inset(folder):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
        "grade": {"saturation": -0.5},
    }
    built = pmag("build", json.dumps(shots(inset)))
    printed = CliRunner().invoke(app, ["build"]).stdout
    [shown] = json.loads(printed)["insets"]
    assert shown["grade"] == {"saturation": -0.5}
    assert pmag("build", printed)["revision"] == built["revision"]


def test_a_filled_inset_flickers_as_its_opacity_keys_say(folder):
    on_off_on = [
        {"at": 0.2, "value": 1},
        {"at": 0.3, "value": 0, "ease": "hold"},
        {"at": 0.4, "value": 1, "ease": "hold"},
    ]
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.5,
        "box": box(0.5, 0.5, 0.5, 0.5, opacity=on_off_on),
        "fill": "#0000ff",
    }
    pmag("build", json.dumps(shots(inset)))
    frames = draft_frames()
    shown = [seen(frames, n, 0.5, 0.5) for n in (7, 10, 13)]
    assert shown == ["blue", "red", "blue"]


def test_a_matted_inset_puts_its_matte_version_in_the_render_stamp(folder):
    pmag("build", json.dumps(shots()))
    assert "mattes/wipe" not in render.render_step(folder, final=False).inputs()
    pmag("build", json.dumps(matted({"matte": "wipe"})))
    assert "mattes/wipe" in render.render_step(folder, final=False).inputs()


def through_box_of(file_size, frame, box_edges, mode="fit"):
    from pocketmagpie import compose
    from pocketmagpie.insets import InsetBox

    x, y, width, height = box_edges
    inset = SimpleNamespace(
        subject=None,
        box=InsetBox(x=x, y=y, width=width, height=height),
    )
    file = SimpleNamespace(
        video=SimpleNamespace(width=file_size[0], height=file_size[1])
    )
    scene = SimpleNamespace(frame=frame, mode=mode, framing=Framing())
    through = compose._through_box(inset, file, scene, None)
    return through, compose.box_pixels(inset, frame, 1)


@pytest.mark.parametrize(
    "box_edges",
    [
        (0.3722, 0.333, 0.4403, 0.3822),
        (0.5647, 0.2455, 0.1659, 0.4448),
        (0.5, 0.05, 0.3, 0.1),
        (0.5, 0.5, 0.3333, 0.3333),
        (0.1667, 0.5, 0.3333, 1),
        (0.5, 0.9, 0.2, 0.2),
    ],
)
def test_a_window_picture_never_reaches_past_its_box(box_edges):
    through, box = through_box_of((3840, 2160), (1080, 1920), box_edges)
    shown = through.cut.size if through.cut else (2, 2)
    at_x, at_y = (int(each) for each in through.at.split(":"))
    assert at_x + shown[0] <= box[0]
    assert at_y + shown[1] <= box[1]


@pytest.mark.parametrize(
    "box_edges",
    [(0.456, 0.2428, 0.6896, 0.1374), (0.3722, 0.333, 0.4403, 0.3822)],
)
def test_a_window_inside_a_filled_frame_fills_its_whole_box(box_edges):
    through, box = through_box_of((1080, 1920), (1920, 1080), box_edges, mode="fill")
    assert through.cut.size == box
    assert through.at == "0:0"


def test_a_window_wholly_over_a_bar_shows_black(folder):
    pmag("set", "framing.default_mode=fit")
    plan = window_shot(RED, box(0.5, 0.1, 0.5, 0.1))
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    height, width = frames.shape[1:3]
    over_the_bar = frames[
        12, int(0.06 * height) : int(0.14 * height), width // 3 : -width // 3
    ]
    assert over_the_bar.max() <= 3


def test_a_window_can_fit_the_shot_inside_its_box_while_the_reel_fills(folder):
    top = box(0.5, 0.3, 0.5, 0.2)
    pmag("build", json.dumps(window_shot(GRADIENT, top)))
    filled = draft_frames()
    plan = window_shot(GRADIENT, top)
    plan["insets"][0]["crops"] = {"reels_vertical": {"mode": "fit"}}
    pmag("build", json.dumps(plan))
    fitted = draft_frames()
    inside = (12, slice(68, 88), slice(50, 130))
    assert filled[inside].min() > 20
    assert fitted[inside].max() < 5


def test_a_window_can_blur_the_shot_behind_the_fitted_picture(folder):
    plan = window_shot(GRADIENT, box(0.5, 0.3, 0.5, 0.2))
    plan["insets"][0]["crops"] = {"reels_vertical": {"mode": "fit", "behind": "blur"}}
    pmag("build", json.dumps(plan))
    assert draft_frames()[12, 68:88, 50:130].min() > 20


@pytest.mark.parametrize(
    ("placed", "region"),
    [
        (box(0.5, 0.29, 0.5, 0.2), (0.2, 0.38, 0.3, 0.7)),
        (box(0.5, 0.1, 0.5, 0.1), (0.06, 0.14, 0.3, 0.7)),
    ],
    ids=["across the edge of the picture", "wholly over a bar"],
)
def test_a_window_shows_the_blur_the_shot_has_there(folder, placed, region):
    pmag("set", "framing.default_mode=fit", "framing.behind=blur")
    pmag("build", json.dumps({"clips": [{"clip": GRADIENT, "in": 0, "until": 1}]}))
    alone = box_pixels(draft_frames(), region)
    pmag("build", json.dumps(window_shot(GRADIENT, placed)))
    assert np.abs(box_pixels(draft_frames(), region) - alone).max() <= 6
    assert alone.mean() > 20


@pytest.mark.parametrize(
    "framed",
    [
        ("behind=black", "fit_scale=0.8"),
        ("behind=black", "fit_round=0.6"),
        ("behind=#0000ff", "fit_scale=0.8", "fit_round=0.6", "fit_soft=0.01"),
        ("behind=blur", "fit_scale=0.8", "fit_round=0.6"),
    ],
    ids=["smaller", "round", "smaller and soft over a colour", "over a blur"],
)
def test_a_window_shows_a_framed_shot_as_the_shot_is_shown(folder, framed):
    settings = [f"framing.{each}" for each in ("default_mode=fit", *framed)]
    pmag("set", *settings)
    corner = box(0.1, 0.05, 0.1, 0.05)
    pmag("build", json.dumps(window_shot(GRADIENT, corner)))
    shot = draft_frames()[12].astype(int)
    pmag("build", json.dumps(window_shot(GRADIENT, box(0.2, 0.35, 0.4, 0.2))))
    assert np.abs(draft_frames()[12].astype(int) - shot).max() <= 6


def in_small_clip(x, y):
    return 0.5 + (x - 0.5) / 2, 0.5 + (y - 0.5) * 135 / 320 / 2


def test_a_cut_out_of_a_window_lands_on_the_smaller_picture(folder):
    pmag("set", "framing.default_mode=fit", "framing.fit_scale=0.5")
    cached_cutout(folder, FIRST_PIECE, area_of(0, 0, 0.2, 1))
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, LANDS_FIRST))))
    points = (in_small_clip(0.1, 0.5), in_small_clip(0.4, 0.5))
    assert shown_at(draft_frames(), AFTER_THE_FIRST, *points) == ["green", "red"]


def test_an_effect_on_an_object_lands_on_the_smaller_picture(folder):
    pmag("set", "framing.default_mode=fit", "framing.fit_scale=0.5")
    cached_cutout(folder, FIRST_PIECE, area_of(0, 0, 0.5, 1), end=1)
    painted = {
        "effect": "flat",
        "from": 0,
        "to": 1,
        "settings": {"colour": "#0000ff", "object": {"at": list(FIRST_PIECE)}},
    }
    green = {"clip": GREEN, "in": 0, "until": 1}
    pmag("build", json.dumps({"clips": [green], "effects": [painted]}))
    points = (in_small_clip(0.25, 0.5), in_small_clip(0.75, 0.5), (0.1, 0.5))
    assert shown_at(draft_frames(), 12, *points) == ["blue", "green", "other"]


def test_an_inset_that_fits_shows_the_colour_behind_it(folder):
    fitted = {"reels_vertical": {"mode": "fit", "behind": "#0000ff"}}
    plan = shots(
        {"clip": GREEN, "in": 0, "from": 0.2, "to": 0.8, "box": box(0.5, 0.5, 0.6, 0.5)}
        | {"crops": fitted}
    )
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    assert seen(frames, 12, 0.5, 0.5) == "green"
    assert seen(frames, 12, 0.5, 0.5 - 0.2) == "blue"


CUT_OUT_SHAPE = (240, 320)
FIRST_PIECE, SECOND_PIECE = (0.25, 0.35), (0.75, 0.65)
FIRST_AREA, SECOND_AREA = (0.1, 0.2, 0.4, 0.5), (0.6, 0.5, 0.9, 0.8)
BEFORE_ANY_PIECE, AFTER_THE_FIRST, AFTER_BOTH = 8, 14, 20
SOON_AFTER_THE_START, NEAR_THE_END = 7, 22
LANDS_FIRST, LANDS_SECOND = 0.4, 0.6
PUSH_IN = {"zoom": [{"at": 0.3, "value": 1}, {"at": 0.7, "value": 1.4}]}


def area_of(left, top, right, bottom):
    height, width = CUT_OUT_SHAPE
    area = np.zeros(CUT_OUT_SHAPE, bool)
    area[
        int(top * height) : int(bottom * height), int(left * width) : int(right * width)
    ] = True
    return area


def cached_cutout(
    folder,
    at,
    area,
    *,
    start=0,
    end=None,
    of=Of.things,
    clip=GREEN,
    shape=CUT_OUT_SHAPE,
    good=True,
):
    file = next(each for each in clips(folder) if each.clip == clip)
    rate = proxy_fps(folder, file)
    end = rounded(start + 1 / rate) if end is None else end
    first, _ = frame_range(start, end, rate)

    def matte_on(frame):
        return area(frame - first) if callable(area) else area

    return save_fake_cutouts(
        folder, clip, start, end, of, at, shape, matte_on, good=good
    )


STEADY = {"smoothing": 1, "edges": "zoom"}


def snapping(*pieces, frozen=True, **more):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "freeze": frozen,
        "window": True,
        "box": box(0.5, 0.5, 1, 1),
        "matte": {"matte": "subject", "settings": {"pieces": list(pieces)}},
    }
    return shots(inset | more)


def piece(at, lands, **more):
    return {"at": list(at), "lands": lands} | more


def in_fitted_clip(x, y):
    return x, 0.5 + (y - 0.5) * 135 / 320


def shown_at(frames, number, *points):
    return [seen(frames, number, *at) for at in points]


def refusal_of(arguments):
    result = CliRunner().invoke(app, arguments)
    assert result.exit_code != 0
    return result.output + result.stderr


def build_refusal(plan):
    return refusal_of(["build", json.dumps(plan)])


def render_refusal():
    return refusal_of(["render", "--draft"])


def test_a_frozen_window_shows_each_piece_of_the_next_shot_from_the_beat_it_lands(
    folder,
):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    cached_cutout(folder, SECOND_PIECE, area_of(*SECOND_AREA))
    plan = snapping(
        piece(FIRST_PIECE, LANDS_FIRST), piece(SECOND_PIECE, LANDS_SECOND, of="things")
    )
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    one, two = in_fitted_clip(0.25, 0.35), in_fitted_clip(0.75, 0.65)
    outside = in_fitted_clip(0.5, 0.2)
    points = (one, two, outside)
    assert shown_at(frames, BEFORE_ANY_PIECE, *points) == ["red"] * 3
    assert shown_at(frames, AFTER_THE_FIRST, *points) == ["green", "red", "red"]
    assert shown_at(frames, AFTER_BOTH, *points) == ["green", "green", "blue"]


def test_a_filled_subject_inset_shows_the_colour_only_where_the_piece_is(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST))
    plan["insets"][0]["fill"] = "#0000ff"
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    inside, outside = in_fitted_clip(0.25, 0.35), in_fitted_clip(0.5, 0.2)
    assert shown_at(frames, AFTER_THE_FIRST, inside, outside) == ["blue", "red"]


def test_a_subject_matte_leaves_the_bars_of_a_fitted_inset_empty(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST))
    plan["insets"][0]["fill"] = "white"
    plan["insets"][0]["matte"]["cells"] = {"columns": 6, "rows": 12, "share": 0.05}
    pmag("build", json.dumps(plan))
    assert draft_frames()[AFTER_THE_FIRST][:4].max() < 8


def test_pieces_that_share_a_time_land_together_in_groups(folder):
    pmag("set", "framing.default_mode=fit")
    places = [0.05 + 0.1 * number for number in range(10)]
    groups = [0.3] * 3 + [0.4] * 2 + [0.5] * 5
    for x in places:
        cached_cutout(folder, (x, 0.5), area_of(x - 0.04, 0.3, x + 0.04, 0.7))
    pieces = [piece((x, 0.5), at) for x, at in zip(places, groups, strict=True)]
    pmag("build", json.dumps(snapping(*pieces)))
    frames = draft_frames()
    landed = [
        shown_at(frames, round(time * FPS), *((x, 0.5) for x in places)).count("green")
        for time in (0.25, 0.35, 0.45, 0.55)
    ]
    assert landed == [0, 3, 5, 10]


def test_a_piece_lands_where_the_framed_part_of_the_clip_is(folder):
    cached_cutout(folder, FIRST_PIECE, area_of(0.5, 0, 0.711, 1))
    cached_cutout(folder, SECOND_PIECE, area_of(0, 0, 0.2, 1))
    pmag(
        "build",
        json.dumps(snapping(piece(FIRST_PIECE, 0.3), piece(SECOND_PIECE, 0.3))),
    )
    frames = draft_frames()
    across = [(x, 0.5) for x in (0.1, 0.3, 0.7, 0.9)]
    assert shown_at(frames, 10, *across) == ["red", "red", "green", "green"]


def test_a_piece_lands_where_the_picture_is_when_a_blur_is_behind_a_fitted_window(
    folder,
):
    pmag("set", "framing.default_mode=fit", "framing.behind=blur")
    cached_cutout(folder, FIRST_PIECE, area_of(0, 0, 0.2, 1))
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, LANDS_FIRST))))
    frames = draft_frames()
    in_the_picture = in_fitted_clip(0.1, 0.5)
    above_the_picture = in_fitted_clip(0.1, 0.5)[0], 0.1
    beside = in_fitted_clip(0.6, 0.5)
    points = (in_the_picture, above_the_picture, beside)
    assert shown_at(frames, AFTER_THE_FIRST, *points) == ["green", "red", "red"]


def test_a_playing_window_follows_a_cut_out_that_moves(folder):
    def sliding(number):
        left = 0.1 + 0.02 * number
        return area_of(left, 0.2, left + 0.2, 0.8)

    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, sliding, end=0.6)
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, 0.2), frozen=False)))
    frames = draft_frames()
    across = [in_fitted_clip(x, 0.5) for x in (0.2, 0.6)]
    assert shown_at(frames, SOON_AFTER_THE_START, *across) == ["green", "red"]
    assert shown_at(frames, NEAR_THE_END, *across) == ["blue", "green"]


def test_a_cut_out_saved_for_in_is_found_though_in_plus_a_look_is_float_noise(
    folder,
):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA), start=0.2)
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, LANDS_FIRST), **{"in": 0.2})))
    frames = draft_frames()
    assert shown_at(frames, AFTER_THE_FIRST, in_fitted_clip(0.25, 0.35)) == ["green"]


def test_of_people_reads_the_people_cut_out_and_not_the_things_one(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA), of=Of.people)
    cached_cutout(folder, FIRST_PIECE, area_of(*SECOND_AREA), of=Of.things)
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, LANDS_FIRST, of="people"))))
    frames = draft_frames()
    people, things = in_fitted_clip(0.25, 0.35), in_fitted_clip(0.75, 0.65)
    assert shown_at(frames, AFTER_THE_FIRST, people, things) == ["green", "red"]


def test_dilate_grows_every_cut_out_by_a_part_of_the_picture_height(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST))
    plan["insets"][0]["matte"]["settings"]["dilate"] = 0.1
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    just_outside, far_outside = in_fitted_clip(0.43, 0.35), in_fitted_clip(0.7, 0.35)
    assert shown_at(frames, AFTER_THE_FIRST, just_outside, far_outside) == [
        "green",
        "red",
    ]


@pytest.mark.parametrize(
    ("plan", "says"),
    [
        (
            snapping(piece(FIRST_PIECE, 0.8)),
            "lands at 0.8 s, which is not before the inset's end",
        ),
        (
            snapping(piece(FIRST_PIECE, 0.3), frozen=False, steady=STEADY),
            "but this one has steady",
        ),
        (
            snapping(
                piece(FIRST_PIECE, 0.3),
                moves=[{"move": "frame", "settings": PUSH_IN}],
            ),
            "but this one has moves",
        ),
    ],
)
def test_a_subject_matte_that_cannot_follow_its_inset_is_refused_with_its_fix(
    folder, plan, says
):
    refusal = build_refusal(plan)
    assert says in refusal
    assert "Fix:" in refusal


def test_a_subject_matte_is_refused_at_build_as_an_effect_mask(folder):
    mask = {"matte": "subject", "settings": {"pieces": [piece(FIRST_PIECE, 0.3)]}}
    effect = {"effect": "flat", "from": 0.2, "to": 0.8, "settings": {"mask": mask}}
    refusal = build_refusal({**shots(), "effects": [effect]})
    assert "subject works only as an inset's matte" in refusal


def test_a_subject_matte_is_refused_at_build_in_a_reveal(folder):
    matte = {"matte": "subject", "settings": {"pieces": [piece(FIRST_PIECE, 0.3)]}}
    then = {"transition": "reveal", "length": 0.2, "settings": {"matte": matte}}
    refusal = build_refusal(shots(then=then))
    assert "subject works only as an inset's matte" in refusal


def test_a_playing_subject_inset_whose_framing_follows_is_refused_at_render(
    folder, monkeypatch
):
    path = (FollowPoint(0, 0.1, 0), FollowPoint(1, 0.2, 0))
    monkeypatch.setattr(
        render, "followed", lambda shown, *_: path if shown.matte else ()
    )
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA), end=0.6)
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, 0.3), frozen=False)))
    refusal = render_refusal()
    assert "does not move with the follow" in refusal
    assert 'Fix: set "freeze": true' in refusal


GRAYS_A_FRAME = 5
FRAMES_IN_A_FULL_MATTE = 45
FRAMES_IN_THE_FIRST_MATTE = 5
FASTER = [{"at": 0.2, "value": 1}, {"at": 0.8, "value": 3}]


def add_brightening_clip(folder, rate):
    look = f"color=s=320x240:r={rate}:d=2,format=gray,geq=lum='min(20+{GRAYS_A_FRAME}*N,250)'"
    ffmpeg("-f", "lavfi", "-i", look, "-pix_fmt", "yuv420p", folder.root / "g_new.mp4")
    scan(folder)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        make_proxies(folder)
    pmag("analyse")
    return next(each.clip for each in clips(folder) if each.path.endswith("g_new.mp4"))


@pytest.mark.parametrize(
    ("rate", "playing", "cut", "last"),
    [
        (30, {"speed": 2}, 0.5, 35),
        (30, {"speed": 2, "reverse": True}, 0.5, 35),
        (30, {"speed": FASTER}, 0.5, 35),
        (24, {"speed": 1.5}, 23 / 30, 22),
        (24, {"speed": 1.5, "reverse": True}, 7 / 30, 22),
    ],
    ids=["fast", "backwards", "speeding up", "film", "film backwards"],
)
def test_a_cut_out_stays_on_the_picture_at_any_speed(folder, rate, playing, cut, last):
    def higher_on_each_frame(number):
        shown = FRAMES_IN_THE_FIRST_MATTE + number
        return area_of(0, 0, 1, shown / FRAMES_IN_A_FULL_MATTE)

    clip = add_brightening_clip(folder, rate)
    cached_cutout(
        folder,
        FIRST_PIECE,
        higher_on_each_frame,
        clip=clip,
        end=rounded(last / rate),
    )
    pmag("set", "framing.default_mode=fill", "colour_match=0")
    plan = snapping(piece(FIRST_PIECE, 0.2), frozen=False, **{"clip": clip} | playing)
    cut_in_the_inset = [{"clip": RED, "in": 0, "until": each} for each in (cut, 1)]
    pmag("build", json.dumps(plan | {"clips": cut_in_the_inset}))
    frames = draft_frames()[6:24, :, 90].astype(int)
    is_cut_out = frames[..., 0] - frames[..., 2] < 60
    of_the_matte = (
        is_cut_out.mean(axis=1) * FRAMES_IN_A_FULL_MATTE - FRAMES_IN_THE_FIRST_MATTE
    )
    of_the_picture = (frames[:, 6:20].mean(axis=(1, 2)) - 20) / GRAYS_A_FRAME
    assert of_the_matte.round().tolist() == of_the_picture.round().tolist()


def test_a_passer_by_wipe_is_refused_backwards(folder):
    matte = {"pieces": [piece(FIRST_PIECE, 0.2)], "ahead": "left"}
    plan = snapping(
        frozen=False, reverse=True, matte={"matte": "subject", "settings": matte}
    )
    assert "leave out reverse" in build_refusal(plan)


def test_a_point_on_nothing_is_refused_with_its_piece_number(folder):
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    path = cached_cutout(folder, SECOND_PIECE, area_of(*SECOND_AREA))
    save_no_subject(path, "No clear subject in c003 0-0.1 s. Fix: try another range.")
    plan = snapping(piece(FIRST_PIECE, 0.3), piece(SECOND_PIECE, LANDS_FIRST))
    pmag("build", json.dumps(plan))
    assert "Piece 2: No clear subject in c003" in render_refusal()


def test_every_piece_with_nothing_saved_is_named_with_the_command_to_run(folder):
    plan = snapping(
        piece(FIRST_PIECE, 0.3),
        piece(SECOND_PIECE, 0.4, of="people"),
        piece(FIRST_PIECE, 0.5, guess="largest"),
    )
    pmag("build", json.dumps(plan))
    shown = render_refusal()
    assert "Piece 1: c003 0-0.033333 s has no saved cut-out" in shown
    assert (
        "pmag cutouts c003 --start 0 --end 0.033333 --of things --at 0.25,0.35" in shown
    )
    assert "--of people --at 0.75,0.65" in shown
    assert "--of things --at 0.25,0.35 --guess largest" in shown


def test_more_points_of_a_piece_are_in_the_command_it_prints(folder):
    more = {"also": [[0.3, 0.4]], "without": [[0.1, 0.1]]}
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, 0.3, **more))))
    assert "--at 0.25,0.35 --also 0.3,0.4 --without 0.1,0.1" in render_refusal()


@pytest.mark.parametrize(
    ("good", "says"),
    [(None, "nobody has checked"), (False, "was judged bad: all of it")],
)
def test_a_piece_whose_cut_out_is_not_judged_good_is_not_drawn(folder, good, says):
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA), good=good)
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, 0.3))))
    refusal = render_refusal()
    assert "Piece 1: " in refusal
    assert says in refusal


def test_a_verdict_leaves_the_render_stamp_alone_and_the_next_render_reads_it(folder):
    path = cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, 0.3))))
    pmag("render", "--draft")
    before = render.render_step(folder, final=False).inputs()
    pmag("check-cutout", path.stem, "bad", "--subject", "the box", "--seen", "half")
    assert render.render_step(folder, final=False).inputs() == before
    assert "was judged bad: half" in render_refusal()


def test_pieces_that_land_together_snap_in_as_one(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA), of=Of.people)
    cached_cutout(folder, SECOND_PIECE, area_of(*SECOND_AREA))
    plan = snapping(
        piece(FIRST_PIECE, LANDS_FIRST, of="people"), piece(SECOND_PIECE, LANDS_FIRST)
    )
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    both = (in_fitted_clip(0.25, 0.35), in_fitted_clip(0.75, 0.65))
    assert shown_at(frames, BEFORE_ANY_PIECE, *both) == ["red"] * 2
    assert shown_at(frames, AFTER_THE_FIRST, *both) == ["green"] * 2


def test_the_printed_command_has_the_numbers_that_make_the_key_the_matte_reads(folder):
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST), **{"in": 0.2})
    pmag("build", json.dumps(plan))
    command = re.search(r"--start (\S+) --end (\S+)", render_refusal())
    assert command
    assert command.groups() == ("0.2", "0.233333")


def test_a_cut_out_setting_changes_the_cut_out_inputs_in_the_render_stamp(folder):
    pmag("build", json.dumps(snapping(piece(FIRST_PIECE, 0.3))))
    before = render.render_step(folder, final=False).inputs()
    pmag("set-folder", "cutouts.quality=fast")
    after = render.render_step(folder, final=False).inputs()
    assert after["mattes/subject/inputs"] != before["mattes/subject/inputs"]


def test_a_cut_out_saved_again_with_other_contents_makes_a_new_matte_file(folder):
    mask = Mask(matte="subject", settings={"pieces": [piece(FIRST_PIECE, 0.3)]})
    source = Source(open_folder(folder.root), GREEN, 0, True, 0.2, 18, 0)

    def written():
        return drawn_matte(mask, (320, 240), FPS, 10, folder.state, source)

    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    before = written()
    cached_cutout(folder, FIRST_PIECE, area_of(*SECOND_AREA))
    assert written() != before


STRIPE_WIDTH, STRIPE_START, STRIPES_LEFT_OF_THE_BOX = 6, 96, 92.5
FILLED_BOX_PIXELS_PER_CLIP_PIXEL = 0.75


def stripe(number):
    area = np.zeros(CUT_OUT_SHAPE, bool)
    left = STRIPE_START + STRIPE_WIDTH * number
    area[:, left : left + STRIPE_WIDTH] = True
    return area


def grey(row):
    wide = row.astype(int)
    return (abs(wide[:, 0] - wide[:, 1]) < 20) & (abs(wide[:, 1] - wide[:, 2]) < 20)


def picture_and_matte_frames(frames, first):
    height = frames.shape[1]
    pairs = []
    for number in range(len(frames)):
        row = frames[number, height // 2]
        across = np.flatnonzero(grey(row))
        if len(across):
            picture = round((int(row[across[len(across) // 2]].mean()) - 20) / STEP)
            middle = (across.min() + across.max() + 1) / 2
            clip_x = STRIPES_LEFT_OF_THE_BOX + middle * FILLED_BOX_PIXELS_PER_CLIP_PIXEL
            pairs.append(
                (picture - first, int((clip_x - STRIPE_START) // STRIPE_WIDTH))
            )
    return pairs


@pytest.mark.parametrize("reel_fps", [24, 60])
@pytest.mark.parametrize("look", [0.0, 0.11])
def test_a_playing_cut_out_is_the_clip_frame_the_picture_shows_at_any_reel_rate(
    folder, reel_fps, look
):
    FolderSettings(
        presets={
            "draft": {"long_edge": LONG_EDGE},
            "formats": {"reels_vertical": {"fps": reel_fps}},
        }
    ).save(folder.state / "folder.json")
    pmag("set", "framing.default_mode=fill")
    plan = snapping(piece((0.5, 0.5), 0.3), frozen=False, **{"in": look})
    plan["insets"][0]["clip"] = STEPS
    plan["insets"][0]["window"] = False
    plan["insets"][0]["matte"]["settings"]["fine"] = False
    pmag("build", json.dumps(plan))
    command = re.search(r"--start (\S+) --end (\S+)", render_refusal())
    assert command
    start, end = (float(each) for each in command.groups())
    file = next(each for each in clips(folder) if each.clip == STEPS)
    first = frame_range(start, end, proxy_fps(folder, file))[0]
    cached_cutout(folder, (0.5, 0.5), stripe, start=start, end=end, clip=STEPS)
    pairs = picture_and_matte_frames(draft_frames(), first)
    assert len(pairs) > 5
    assert [each for each in pairs if each[0] != each[1]] == []


def test_soft_is_a_part_of_the_height_of_the_inset_box_for_a_subject_matte(folder):
    pmag("set", "framing.default_mode=fill")
    cached_cutout(folder, FIRST_PIECE, area_of(0, 0, 0.5, 1))
    plan = snapping(
        piece(FIRST_PIECE, LANDS_FIRST), window=False, box=box(0.5, 0.5, 1, 0.1)
    )
    plan["insets"][0]["matte"]["soft"] = 0.5
    pmag("build", json.dumps(plan))
    row = draft_frames()[AFTER_THE_FIRST, LONG_EDGE // 2]
    middle = row.shape[0] // 2
    far = 24
    assert row[middle - far][0] < 20 and row[middle - far][1] > 90
    assert row[middle + far][1] < 40 and row[middle + far][0] > 200


def test_invert_of_a_subject_matte_covers_the_bars_around_a_fitted_picture(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(0, 0, 0.2, 1))
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST))
    plan["insets"][0]["matte"]["invert"] = True
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    in_the_object = in_fitted_clip(0.1, 0.5)
    elsewhere_in_the_picture = in_fitted_clip(0.6, 0.5)
    in_a_bar = (0.5, 0.1)
    assert shown_at(frames, AFTER_THE_FIRST, in_the_object) == ["red"]
    assert shown_at(frames, AFTER_THE_FIRST, elsewhere_in_the_picture) == ["green"]
    x, y = in_a_bar
    bar = frames[AFTER_THE_FIRST, int(y * LONG_EDGE), int(x * 180)]
    assert bar.max() < 40


def test_a_subject_matte_on_a_photo_inset_is_refused_at_build(folder):
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=gray:s=160x90",
        "-frames:v",
        "1",
        folder.root / "p.jpg",
    )
    scan(folder)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        make_proxies(folder)
    [photo] = [each for each in clips(folder) if each.kind == "photo"]
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST))
    plan["insets"][0]["clip"] = photo.clip
    refusal = build_refusal(plan)
    assert "which is a photo. Fix: use a video clip, or another matte" in refusal


def test_a_range_with_no_proxy_frame_is_refused_with_a_fix_and_not_a_command(folder):
    with pytest.raises(UserError, match="shorter than one frame") as refusal:
        saved_cutouts(folder, GREEN, 2.99, 3.0, Target(Of.things, None))
    assert "Fix: land the piece earlier, move `in` earlier" in str(refusal.value)
    assert "pmag cutouts" not in str(refusal.value)


def test_a_written_matte_is_returned_without_reading_the_cut_outs_again(
    folder, monkeypatch
):
    mask = Mask(matte="subject", settings={"pieces": [piece(FIRST_PIECE, 0.3)]})
    source = Source(open_folder(folder.root), GREEN, 0, True, 0.2, 18, 0)
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    written = drawn_matte(mask, (320, 240), FPS, 10, folder.state, source)
    monkeypatch.setattr(
        "pocketmagpie.mattes.subject.load_saved", lambda _: pytest.fail("loaded")
    )
    assert drawn_matte(mask, (320, 240), FPS, 10, folder.state, source) == written


def clip_range_of(monkeypatch, *, duration, clip_fps, reel_fps, clip_in, rate):
    monkeypatch.setattr(
        "pocketmagpie.mattes.subject.clip_video",
        lambda folder, clip: SimpleNamespace(duration=duration, fps=clip_fps),
    )
    on = Window(320, 240, reel_fps, 10, Path("unused"))
    source = Source(None, GREEN, clip_in, True, 0, 10, 0)
    return _clip_range(on, source, 0, rate)


def test_a_frozen_matte_uses_the_clip_frame_the_frozen_picture_holds(monkeypatch):
    start, end = clip_range_of(
        monkeypatch, duration=5, clip_fps=60, reel_fps=24, clip_in=2.0, rate=60
    )
    assert (start, end) == (rounded(121 / 60), rounded(122 / 60))


def test_a_frozen_matte_near_the_clip_end_uses_the_last_frame_the_picture_holds(
    monkeypatch,
):
    start, end = clip_range_of(
        monkeypatch, duration=5, clip_fps=24, reel_fps=30, clip_in=5.0, rate=24
    )
    assert (start, end) == (rounded(119 / 24), rounded(120 / 24))


def test_cells_are_the_same_either_side_of_a_cut_as_in_one_shot(folder):
    def sliding(number):
        left = 0.02 * number
        return area_of(left, 0.2, left + 0.15, 0.8)

    def green(hold, one_shot):
        plan = snapping(piece(FIRST_PIECE, 0.2), frozen=False)
        cells = {"columns": 6, "rows": 1, "hold": hold}
        plan["insets"][0]["matte"]["cells"] = cells
        if one_shot:
            plan["clips"] = [{"clip": RED, "in": 1, "until": 1.1}]
        pmag("build", json.dumps(plan))
        middles = [((column + 0.5) / 6, 0.5) for column in range(6)]
        frames = draft_frames()
        return [
            [colour == "green" for colour in shown_at(frames, n, *middles)]
            for n in range(6, 24)
        ]

    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, sliding, end=0.6)
    held = green(0.3, one_shot=True)
    assert green(0.3, one_shot=False) == held
    assert np.sum(held) > np.sum(green(0, one_shot=True))


BLUE_FLASH = {"colour": "#0000ff", "seconds": 0.1}


def test_a_flash_shows_the_whole_inset_flat_for_its_first_frames(folder):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 13 / FPS,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
        "flash": BLUE_FLASH,
    }
    pmag("build", json.dumps(shots(inset)))
    frames = draft_frames()
    shown = [seen(frames, n, 0.5, 0.5) for n in (13, 14, 15, 16, 20)]
    assert shown == ["blue", "blue", "blue", "green", "green"]
    assert seen(frames, 14, 0.1, 0.1) == "red"


def test_each_piece_flashes_as_it_lands_and_then_shows_itself(folder):
    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, area_of(*FIRST_AREA))
    cached_cutout(folder, SECOND_PIECE, area_of(*SECOND_AREA))
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST), piece(SECOND_PIECE, LANDS_SECOND))
    plan["insets"][0]["flash"] = {"seconds": 5 / FPS}
    pmag("build", json.dumps(plan))
    frames = draft_frames()
    one, two = in_fitted_clip(0.25, 0.35), in_fitted_clip(0.75, 0.65)
    outside = in_fitted_clip(0.5, 0.2)
    expected = {
        11: ["red", "red", "red"],
        12: ["other", "red", "red"],
        16: ["other", "blue", "blue"],
        17: ["green", "blue", "blue"],
        19: ["green", "other", "blue"],
        23: ["green", "green", "blue"],
    }
    assert {n: shown_at(frames, n, one, two, outside) for n in expected} == expected


def test_a_cell_held_after_the_piece_left_it_flashes_too(folder):
    def sliding(number):
        left = 0.05 * number
        return area_of(left, 0.2, left + 0.15, 0.8)

    pmag("set", "framing.default_mode=fit")
    cached_cutout(folder, FIRST_PIECE, sliding, end=0.6)
    plan = snapping(piece(FIRST_PIECE, 0.2), frozen=False)
    plan["insets"][0] |= {"flash": {"colour": "#0000ff", "seconds": 8 / FPS}}
    plan["insets"][0]["matte"]["cells"] = {"columns": 6, "rows": 1, "hold": 0.5}
    pmag("build", json.dumps(plan))
    first_cell = (0.5 / 6, 0.5)
    frames = draft_frames()
    seen = [shown_at(frames, n, first_cell)[0] for n in range(6, 16)]
    assert seen == ["blue"] * 8 + ["green"] * 2


def test_a_flash_is_saved_only_when_given_and_is_white_and_short_by_default(folder):
    inset = {
        "clip": GREEN,
        "in": 0,
        "from": 0.2,
        "to": 0.8,
        "box": box(0.5, 0.5, 0.5, 0.5),
    }
    pmag("build", json.dumps(shots(inset)))
    assert "flash" not in load_revision(folder).fingerprinted()["insets"][0]
    built = pmag("build", json.dumps(shots(inset | {"flash": {}})))
    [saved] = load_revision(folder).fingerprinted()["insets"]
    assert saved["flash"] == {"colour": "white", "seconds": 0.04}
    printed = CliRunner().invoke(app, ["build"]).stdout
    assert json.loads(printed)["insets"][0]["flash"] == {}
    assert pmag("build", printed)["revision"] == built["revision"]
    levels = draft_frames()[[5, 6, 7], LONG_EDGE // 2, 90].astype(int)
    assert levels[1].min() > 230
    assert named_colour(levels[2]) == "green"


def test_a_flash_that_an_inverted_cut_out_would_never_show_is_refused(folder):
    plan = snapping(piece(FIRST_PIECE, LANDS_FIRST))
    plan["insets"][0] |= {"flash": {}}
    plan["insets"][0]["matte"]["invert"] = True
    refusal = build_refusal(plan)
    assert "flash would never show" in refusal
    assert "Fix:" in refusal
    plan["insets"][0]["matte"]["cells"] = {"columns": 6, "rows": 12}
    pmag("build", json.dumps(plan))


YELLOW = "c007"
NEW_SHOT = {"clip": YELLOW, "in": 0, "until": 0.5}


@pytest.mark.parametrize(
    "part",
    [
        {"clips": [NEW_SHOT]},
        {"insets": [{"clip": YELLOW, "in": 0, "from": 0, "to": 0.5, "box": WHOLE}]},
        {
            "collages": [
                {
                    "from": 0,
                    "to": 0.5,
                    "columns": 1,
                    "rows": 1,
                    "cells": [{"clip": YELLOW, "in": 0}],
                }
            ]
        },
    ],
    ids=["shot", "inset", "collage"],
)
def test_build_asks_for_analyse_for_a_clip_scanned_after_it(folder, part):
    solid(folder.root / "g_yellow.mp4", "yellow")
    scan(folder)
    plan = json.dumps(shots() | part)
    assert f"{YELLOW} was added since pmag analyse last ran. Fix: pmag analyse" in (
        fails("build", plan)
    )


PASSING = dict.fromkeys(range(3, 6), (0.6, 0.9)) | dict.fromkeys(
    range(9, 12), (0.2, 0.5)
)
OWN_FRAMES = 18


def passer_by(spans=PASSING):
    def area(number):
        left, right = spans.get(number, (0, 0))
        return area_of(left, 0.4, right, 0.7)

    return area


def ahead_frames(
    folder, ahead, skipped=0, points=(FIRST_PIECE,), length=OWN_FRAMES, **more
):
    pieces = [piece(each, 0.2) for each in points]
    settings = {"pieces": pieces, "ahead": ahead} | more
    mask = Mask(matte="subject", settings=settings)
    source = Source(open_folder(folder.root), GREEN, 0, False, 0.2, length, skipped)
    frames = length - skipped
    graph = drawn_matte(mask, (320, 240), FPS, frames, folder.state, source)
    raw = run_tool(
        "ffmpeg", "-filter_complex", graph, "-f", "rawvideo", "-pix_fmt", "gray"
    )
    return np.frombuffer(raw, np.uint8).reshape(-1, 240, 320) > 128


def white_at(frame, *points):
    return [bool(frame[round(y * 240), round(x * 320)]) for x, y in points]


def passing_frames(folder, **more):
    cached_cutout(folder, FIRST_PIECE, passer_by(), end=OWN_FRAMES / FPS)
    return ahead_frames(folder, "left", **more)


def test_ahead_shows_every_row_up_to_the_far_edge_of_the_passer_by(folder):
    frame = passing_frames(folder)[4]
    above, beside, past = (0.1, 0.1), (0.1, 0.55), (0.95, 0.55)
    assert white_at(frame, above, beside, (0.8, 0.95), past) == [1, 1, 1, 0]


def test_ahead_shows_everything_before_the_passer_by_is_seen_and_nothing_after(folder):
    frames = passing_frames(folder)
    assert frames[:3].all()
    assert not frames[12:].any()


WALK_FRAMES = 16
EVEN_WALK = 300 - 12 * np.arange(WALK_FRAMES)
JITTER = np.array([6, -6, 4, -5, 6, -4, 5, -6, 6, -3, 4, -6, 5, -5, 6, -6])
HEAD_ROW, BODY_ROW = 60, 180


def walking(rights):
    def area(number):
        right = rights[number] if number < len(rights) else None
        if right is None:
            return area_of(0, 0, 0, 0)
        return area_of(max(0, right - 100) / 320, 0.4, right / 320, 1)

    return area


def walk_edges(folder, rights, row=BODY_ROW, **more):
    end = len(rights) / FPS
    cached_cutout(folder, FIRST_PIECE, walking(rights), end=end)
    frames = ahead_frames(folder, "left", length=len(rights), **more)
    return frames[:, row].sum(axis=1)


def test_ahead_steadies_the_edge_of_a_jittery_walk(folder):
    edges = walk_edges(folder, list(EVEN_WALK + JITTER))
    assert np.abs(np.diff(edges) - np.diff(EVEN_WALK)).max() <= 2


def test_ahead_draws_the_edge_of_a_jittery_walk_on_the_inside(folder):
    edges = walk_edges(folder, list(EVEN_WALK + JITTER))
    assert ((EVEN_WALK - 10 <= edges) & (edges <= EVEN_WALK)).all()


def test_ahead_walks_evenly_from_the_frame_it_leaves_the_edge(folder):
    walk = np.minimum(320, 380 - 12 * np.arange(20))
    assert np.abs(walk_edges(folder, list(walk)) - walk).max() <= 1


def test_ahead_stays_open_where_a_foot_enters_before_the_leg_behind_it(folder):
    foot, leg = [250, 238, 226], [320] * 4 + list(308 - 12 * np.arange(12))
    assert list(walk_edges(folder, foot + leg)[:7]) == [320] * 7


@pytest.mark.parametrize("smooth", [0, 0.2])
def test_ahead_crosses_a_gap_evenly(folder, smooth):
    rights = [None if 5 <= n < 10 else right for n, right in enumerate(EVEN_WALK)]
    edges = walk_edges(folder, rights, smooth=smooth)
    assert np.abs(edges - EVEN_WALK).max() <= 1


def test_ahead_ignores_someone_who_comes_in_once_the_passer_by_has_left(folder):
    walk = 300 - 20 * np.arange(15)
    edges = walk_edges(folder, [*walk, None, None, None, *[320] * 4])
    assert np.abs(edges[:10] - walk[:10]).max() <= 6
    assert (edges[-4:] == 0).all()


def test_ahead_without_smoothing_follows_each_frame_but_never_goes_back(folder):
    rights = [300, 300, 300, 200, 200, 200, 260, 260, 260, 120, 120, 120]
    edges = walk_edges(folder, rights, smooth=0)
    assert list(edges) == [300] * 3 + [200] * 6 + [120] * 3


def test_ahead_does_not_bring_back_the_rows_above_a_head_that_leaves_first(folder):
    def area(number):
        head = 160 - 16 * number
        body = area_of(0, 0.6, (300 - 12 * number) / 320, 1)
        return body | area_of(max(0, head - 40) / 320, 0.3, max(0, head) / 320, 0.6)

    end = WALK_FRAMES / FPS
    cached_cutout(folder, FIRST_PIECE, area, end=end)
    frames = ahead_frames(folder, "left", length=WALK_FRAMES)
    above = frames[:, HEAD_ROW].sum(axis=1)
    assert (np.diff(above) <= 0).all()
    assert above[-1] == 0


def test_ahead_draws_the_edge_of_the_one_of_two_that_is_still_crossing(folder):
    end = OWN_FRAMES / FPS
    leader = dict.fromkeys(range(3, 9), (0.1, 0.3))
    follower = dict.fromkeys(range(3, 12), (0.4, 0.6))
    cached_cutout(folder, FIRST_PIECE, passer_by(leader), end=end)
    cached_cutout(folder, SECOND_PIECE, passer_by(follower), end=end)
    frames = ahead_frames(folder, "left", points=(FIRST_PIECE, SECOND_PIECE))
    assert (frames[3:12, BODY_ROW].sum(axis=1) == 192).all()
    assert not frames[12:].any()


@pytest.mark.parametrize("skipped", [7, 13])
def test_ahead_draws_the_same_in_a_later_segment(folder, skipped):
    frames = passing_frames(folder)
    assert (ahead_frames(folder, "left", skipped) == frames[skipped:]).all()


@pytest.mark.parametrize(
    ("ahead", "shown", "hidden"),
    [
        ("right", (0.95, 0.1), (0.1, 0.1)),
        ("up", (0.1, 0.1), (0.1, 0.9)),
        ("down", (0.95, 0.9), (0.95, 0.1)),
    ],
)
def test_ahead_shows_the_side_it_names(folder, ahead, shown, hidden):
    cached_cutout(folder, FIRST_PIECE, passer_by(), end=OWN_FRAMES / FPS)
    frame = ahead_frames(folder, ahead)[4]
    assert white_at(frame, shown, hidden) == [1, 0]


def test_a_subject_matte_without_ahead_is_saved_as_before():
    settings = {"pieces": [piece(FIRST_PIECE, 0.3)]}
    saved = Mask(matte="subject", settings=settings).settings
    assert not {"ahead", "smooth"} & saved.keys()


def test_smooth_without_ahead_is_refused_with_its_fix():
    settings = {"pieces": [piece(FIRST_PIECE, 0.3)], "smooth": 0.5}
    with pytest.raises(ValueError, match=r"Fix: leave out smooth"):
        Mask(matte="subject", settings=settings)


@pytest.mark.parametrize(
    ("changed", "lands", "says"),
    [
        ({"freeze": True}, 0.2, "nothing moves"),
        ({"flash": {}}, 0.2, "flash"),
        ({}, 0.4, "lands after the inset starts"),
    ],
)
def test_ahead_that_cannot_follow_a_passer_by_is_refused_with_its_fix(
    folder, changed, lands, says
):
    plan = snapping(piece(FIRST_PIECE, lands), frozen=False, **changed)
    plan["insets"][0]["matte"]["settings"]["ahead"] = "left"
    refusal = build_refusal(plan)
    assert says in refusal
    assert "Fix:" in refusal
