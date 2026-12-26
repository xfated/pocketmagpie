import json
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import fails, pmag, save_fake_cutouts
from test_object_keys import (
    LONG_EDGE,
    SHAPE,
    SLOW_MOTION,
    asked_range,
    change_the_saved_shot,
    folder,
    followed_track,
    moving_box,
    shot,
    trip,
)
from typer.testing import CliRunner

from pocketmagpie import effects
from pocketmagpie.assemble import load_revision
from pocketmagpie.cli import app
from pocketmagpie.cutouts import Of
from pocketmagpie.layers import trace as tracing
from pocketmagpie.render import render_inputs
from pocketmagpie.steady import Steady
from pocketmagpie.tools import run_tool

__all__ = ["folder", "trip"]

FPS = 30
AT = [0.4, 0.5]
RED = "#ff0000"
DRAFT = (180, LONG_EDGE)


def save_cutouts(folder, clip, start, end, area):
    save_fake_cutouts(folder, clip, start, end, Of.things, tuple(AT), SHAPE, area)


def settings(**more):
    return {"around": {"at": AT}, "colour": RED, "line": 0.006, "smooth": 0, **more}


def build(playing, *others, from_=0, to=None, effect=None):
    to = playing["until"] if to is None else to
    use = {"effect": "trace", "from": from_, "to": to}
    use["settings"] = settings() if effect is None else effect
    shots = [playing, *others]
    pmag("build", json.dumps({"clips": shots, "effects": [use]}))


def rendering():
    return CliRunner().invoke(app, ["render", "--draft", "--json"])


def refusal():
    result = rendering()
    assert result.exit_code != 0, result.stdout
    return " ".join((result.output + result.stderr).split())


def pictures():
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, *DRAFT[::-1], 3).astype(int)


def red(picture):
    r, g, b = picture[..., 0], picture[..., 1], picture[..., 2]
    return (r - g > 100) & (r - b > 100)


def white(picture):
    return picture.min(axis=2) > 160


def bounds(found):
    rows, columns = np.nonzero(found)
    assert len(rows)
    return np.array([columns.min(), rows.min(), columns.max() + 1, rows.max() + 1])


def line_of(traced, plain):
    return np.abs(traced - plain).max(axis=2) > 18


def with_and_without_the_line(folder, playing, area=moving_box):
    build(playing, effect=settings(colour="black"))
    save_cutouts(folder, *asked_range(refusal()), area)
    traced = pictures()
    pmag("build", json.dumps({"clips": [playing], "effects": []}))
    return traced, pictures()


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
def test_the_line_is_on_the_objects_edge_on_every_frame(folder, playing):
    pmag("set", "framing.default_mode=fit")
    traced, plain = with_and_without_the_line(folder, playing)
    assert len(traced) == len(plain) == round(playing["until"] * FPS)
    for frame, (line, object_) in enumerate(zip(traced, plain, strict=True)):
        off = np.abs(bounds(line_of(line, object_)) - bounds(white(object_)))
        assert off.max() <= 2, frame


def test_the_line_follows_the_crop_of_a_filled_format(folder):
    traced, plain = with_and_without_the_line(folder, shot())
    for frame in range(12, 27):
        line = line_of(traced[frame], plain[frame])
        off = np.abs(bounds(line) - bounds(white(plain[frame])))
        assert off.max() <= 3, frame
    cut_by_the_left_edge = bounds(line_of(traced[6], plain[6]))
    assert cut_by_the_left_edge[0] >= 2
    assert bounds(white(plain[6]))[0] == 0


def test_a_second_shot_is_traced_from_its_own_footage(folder):
    pmag("set", "framing.default_mode=fit")
    first = shot(clip="c002", in_=0, until=0.5)
    second = shot(in_=0.5, until=1.2)
    build(first, second, from_=0.5, to=1.2)
    save_cutouts(folder, *asked_range(refusal()), moving_box)
    traced = pictures()
    assert not red(traced[14]).any()
    for frame in (15, 25, 35):
        middle = bounds(red(traced[frame]))[[0, 2]].mean() / DRAFT[0]
        assert middle == pytest.approx((40 + 3 * frame) / 320, abs=0.012)


def test_without_a_saved_cut_out_the_render_prints_the_command(folder):
    build(shot(), effect=settings(around={"at": AT, "of": "people"}))
    shown = refusal()
    assert "pmag cutouts c001 --start 0.5 --end 2 --of people --at 0.4,0.5" in shown
    assert "then render again" in shown


def test_an_effect_that_runs_past_its_shot_is_refused_with_the_times_that_fit(folder):
    build(shot(until=1), shot(clip="c002", in_=0, until=2), from_=0.5, to=1.5)
    shown = refusal()
    assert "runs past shot 1, which runs from 0 to 1 s" in shown
    assert "Fix: give times inside 0.5 to 1 s" in shown


@pytest.mark.parametrize(
    ("changed", "says"),
    [
        ({"steady": Steady(smoothing=1, edges="zoom")}, "is steadied"),
        ({"track": followed_track(0.1, 0.5, 0.9)}, "framing.follow=false"),
    ],
    ids=["steadied", "followed"],
)
def test_a_shot_that_moves_the_picture_is_refused(folder, changed, says):
    build(shot())
    change_the_saved_shot(folder, **changed)
    shown = refusal()
    assert says in shown
    assert "the line doesn't follow" in shown
    assert "Fix:" in shown


def test_the_inputs_of_a_render_change_with_the_cut_out_settings(folder):
    build(shot())
    before = render_inputs(folder, load_revision(folder))
    pmag("set-folder", "cutouts.steady=0")
    after = render_inputs(folder, load_revision(folder))
    assert before["effects/trace/inputs"] != after["effects/trace/inputs"]
    pmag("build", json.dumps({"clips": [shot()], "effects": []}))
    plain = render_inputs(folder, load_revision(folder))
    assert "effects/trace/inputs" not in plain


WIDTH, HEIGHT = 360, 640
GRID = (360, 640)


def rectangle(left, top, right, bottom):
    matte = np.zeros(GRID[::-1], np.uint8)
    matte[max(top, 0) : max(bottom, 0), max(left, 0) : max(right, 0)] = 255
    return matte


def drawn(cache, matte, frames=1, size=(WIDTH, HEIGHT), runs_off=False, **more):
    calls = []

    def seen(frame):
        calls.append(frame)
        return matte(frame)

    whole = (0, 0, *size)
    on = effects.Canvas(
        *size,
        FPS,
        0,
        frames / FPS,
        cache,
        0,
        frames,
        "effect",
        objects=lambda pointed: effects.ObjectInShot(
            [cache.name, more], whole, seen, runs_off
        ),
    )
    use = effects.Use(
        effect="trace",
        **{"from": 0},
        to=frames / FPS,
        settings=settings(line=0.006) | more,
    )
    effects.filters(use, on)
    return layer_pictures(cache, size), calls


def layer_pictures(cache, size=(WIDTH, HEIGHT)):
    [made] = cache.glob("trace-*.mkv")
    raw = run_tool("ffmpeg", "-i", made, "-pix_fmt", "gray", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0])


def box(frame):
    return rectangle(100, 200, 260, 400)


BUILDING = 80, 200, 280, 640


def building(frame):
    return rectangle(*BUILDING)


def test_an_object_cut_by_the_bottom_has_no_line_along_the_bottom(tmp_path):
    [picture], _ = drawn(tmp_path, building)
    lit = picture > 127
    assert lit[195:205, 180].any()
    assert lit[400, 75:85].any() and lit[400, 275:285].any()
    assert not lit[620:, 90:270].any()
    assert lit[625, 75:85].any()
    assert not lit[636:].any()


@pytest.mark.parametrize("smooth", [0, 0.004])
def test_a_line_that_runs_off_reaches_the_border_and_not_along_it(tmp_path, smooth):
    [picture], _ = drawn(tmp_path, building, runs_off=True, smooth=smooth, line=0.02)
    lit = picture > 127
    assert lit[HEIGHT - 1, 75:85].any() and lit[HEIGHT - 1, 275:285].any()
    assert not lit[620:, 100:260].any()


def test_a_little_smoothing_keeps_the_line_on_a_corner(tmp_path):
    [picture], _ = drawn(tmp_path, box, smooth=0.0015)
    for across in (100, 260):
        for down in (200, 400):
            assert picture[down - 2 : down + 3, across - 2 : across + 3].max() > 127


def test_offset_moves_the_line_by_that_part_of_the_height(tmp_path):
    found = {}
    for offset in (-0.05, 0, 0.05):
        [picture], _ = drawn(tmp_path / str(offset), box, offset=offset)
        found[offset] = bounds(picture > 127)
    reach = 0.05 * HEIGHT
    grown = found[0.05] - found[0]
    shrunk = found[-0.05] - found[0]
    assert grown == pytest.approx([-reach, -reach, reach, reach], abs=2)
    assert shrunk == pytest.approx([reach, reach, -reach, -reach], abs=2)


def test_frames_without_the_object_show_no_line(tmp_path):
    def sometimes(frame):
        if frame == 1:
            return None
        return rectangle(0, 0, 0, 0) if frame == 2 else building(frame)

    frames, _ = drawn(tmp_path, sometimes, frames=4)
    assert frames[0].any() and frames[3].any()
    assert not frames[1].any() and not frames[2].any()


def sliding_box(frame):
    return rectangle(40 + 6 * frame, 200, 200 + 6 * frame, 360 + frame % 2)


def sliding_building(frame):
    return rectangle(40 + 6 * frame, 300 + frame % 2, 200 + 6 * frame, 640)


def turning_disc(frame):
    matte = np.zeros(GRID[::-1], np.uint8)
    cv2.ellipse(matte, (80 + 6 * frame, 300), (60, 60 + frame % 3), 0, 0, 360, 255, -1)
    return matte


@pytest.mark.parametrize(
    "matte", [sliding_box, sliding_building, turning_disc], ids=["ring", "open", "disc"]
)
def test_the_drawn_start_does_not_jump_on_a_moving_object(tmp_path, matte):
    frames, _ = drawn(tmp_path, matte, frames=20, draw_to=0.08)
    starts = []
    for picture in frames:
        rows, columns = np.nonzero(picture > 127)
        starts.append((columns.mean(), rows.mean()))
    steps = np.diff(np.array(starts), axis=0)
    assert steps == pytest.approx(np.tile((6, 0), (19, 1)), abs=3)


@pytest.mark.parametrize(
    ("begin", "side"),
    [
        ("bottom", (180, 400)),
        ("top", (180, 200)),
        ("left", (100, 300)),
        ("right", (260, 300)),
    ],
)
def test_a_ring_starts_drawing_on_the_side_asked_for(tmp_path, begin, side):
    [picture], _ = drawn(tmp_path, box, begin=begin, draw_to=0.05)
    rows, columns = np.nonzero(picture > 127)
    assert np.hypot(columns.mean() - side[0], rows.mean() - side[1]) < 30


@pytest.mark.parametrize(
    ("begin", "column", "lowest", "highest"),
    [
        ("bottom", 280, 580, 640),
        ("left", 80, 380, 500),
        ("right", 280, 340, 460),
    ],
)
def test_a_line_cut_by_the_border_starts_on_the_side_asked_for(
    tmp_path, begin, column, lowest, highest
):
    [picture], _ = drawn(tmp_path, building, begin=begin, draw_to=0.05)
    rows, columns = np.nonzero(picture > 127)
    assert columns.mean() == pytest.approx(column, abs=4)
    assert lowest < rows.mean() < highest


def test_a_start_behind_the_border_draws_over_the_roof_from_one_side(tmp_path):
    [picture], _ = drawn(tmp_path, building, draw_to=0.5)
    lit = picture > 127
    assert lit[600, 275:285].any() and lit[195:205, 250].any()
    assert not lit[195:205, 110].any() and not lit[600, 75:85].any()


def stepped_building(frame):
    return np.maximum(rectangle(80, 300, 280, 500), rectangle(140, 200, 220, 300))


def test_a_skyline_goes_over_the_top_and_not_along_the_bottom(tmp_path):
    [picture], _ = drawn(tmp_path, stepped_building, skyline=True)
    lit = picture > 127
    for wall_or_roof in ((400, 80), (300, 110), (250, 140), (200, 180), (400, 280)):
        row, column = wall_or_roof
        assert lit[row - 5 : row + 5, column - 5 : column + 5].any(), wall_or_roof
    assert not lit[490:, 90:270].any()


@pytest.mark.parametrize(
    ("begin", "column"),
    [("bottom", 80), ("left", 80), ("top", 80), ("right", 280)],
)
def test_a_skyline_draws_up_from_its_lower_left_or_right_end(tmp_path, begin, column):
    [picture], _ = drawn(
        tmp_path, stepped_building, skyline=True, begin=begin, draw_to=0.2
    )
    rows, columns = np.nonzero(picture > 127)
    assert columns.mean() == pytest.approx(column, abs=4)
    assert rows.max() > 480 and rows.min() > 330


def straight_walls(frame):
    return rectangle(80, 200, 280, 500)


def walls_under_eaves(frame):
    return np.maximum(rectangle(80, 230, 280, 500), rectangle(72, 200, 288, 230))


def walls_that_lean_out(frame):
    matte = np.zeros(GRID[::-1], np.uint8)
    corners = np.array([(70, 200), (290, 200), (280, 500), (80, 500)])
    cv2.fillPoly(matte, [corners], 255)
    return matte


@pytest.mark.parametrize(
    "matte", [straight_walls, walls_under_eaves, walls_that_lean_out]
)
def test_a_skyline_starts_at_the_foot_of_the_wall_on_every_frame(tmp_path, matte):
    def uneven(frame):
        return with_noisy_edges(matte(frame), frame)

    frames, _ = drawn(tmp_path, uneven, frames=8, skyline=True)
    for picture in frames:
        lit = picture > 127
        assert lit[485:, 65:95].any() and lit[485:, 265:295].any()


def leaning_wall_sliding_off_the_left(frame):
    matte = np.zeros(GRID[::-1], np.uint8)
    corners = np.array([(30, 200), (230, 200), (200, 500), (60, 500)])
    cv2.fillPoly(matte, [corners - (6 * frame, 0)], 255)
    return matte


def test_a_skyline_keeps_a_wall_whose_top_is_past_the_border(tmp_path):
    frames, _ = drawn(
        tmp_path,
        leaning_wall_sliding_off_the_left,
        frames=9,
        skyline=True,
        runs_off=True,
        glow=0.1,
    )
    for frame, picture in enumerate(frames):
        foot = 60 - 6 * frame
        assert picture[490:, max(foot - 5, 0) : foot + 5].max() > 200, frame


def test_a_wide_glow_does_not_move_the_start_of_an_object_at_the_border(tmp_path):
    def leaving(frame):
        return rectangle(max(0, 40 - 6 * frame), 200, 200 - 6 * frame, 360)

    starts = []
    for glow in (0, 0.2):
        frames, _ = drawn(
            tmp_path / str(glow),
            leaving,
            frames=14,
            runs_off=True,
            begin="top",
            draw_to=0.03,
            glow=glow,
        )
        starts.append([np.nonzero(each > 200)[1].mean() for each in frames])
    assert starts[1] == pytest.approx(starts[0], abs=8)


def test_a_skyline_leaves_out_what_stands_far_inside_the_widest_part(tmp_path):
    def tree(frame):
        return np.maximum(rectangle(60, 100, 300, 300), rectangle(170, 300, 190, 500))

    [picture], _ = drawn(tmp_path, tree, skyline=True)
    assert np.nonzero(picture > 127)[0].max() < 310


def test_glow_lights_the_shot_beside_the_line_within_its_reach(tmp_path):
    [plain], _ = drawn(tmp_path / "plain", box)
    [glowing], _ = drawn(tmp_path / "glow", box, glow=0.05)
    beside, reach = slice(300, 301), round(0.05 * HEIGHT)
    assert plain[beside, 268] == 0
    assert 0 < glowing[beside, 280] < glowing[beside, 268] < 255
    assert glowing[beside, 260 + reach + 8 :].max() == 0
    assert (glowing >= plain).all()


def test_light_from_the_line_past_the_border_reaches_into_the_shot(tmp_path):
    [picture], _ = drawn(tmp_path, building, runs_off=True, glow=0.03)
    beside = picture[:, 288].astype(int)
    assert beside[500] > 0
    assert beside[HEIGHT - 1] == pytest.approx(beside[500], abs=4)


def test_without_glow_or_skyline_neither_is_saved():
    saved = effects.check("trace", settings(glow=0, skyline=False))
    assert not {"glow", "skyline"} & saved.keys()


def holed(frame):
    matte = rectangle(60, 100, 300, 500)
    matte[200:400, 120:240] = 0
    return matte


def test_holes_are_gone_round_only_when_asked(tmp_path):
    [plain], _ = drawn(tmp_path / "plain", holed)
    [both], _ = drawn(tmp_path / "holes", holed, holes=True)
    assert not plain[195:405, 115:245].any()
    assert both[195:205, 180].any()
    assert plain[95:105, 180].any() and both[95:105, 180].any()


def test_a_speck_far_smaller_than_the_object_has_no_line(tmp_path):
    def specked(frame):
        return building(frame) | rectangle(10, 10, 30, 30) | rectangle(10, 60, 70, 120)

    [picture], _ = drawn(tmp_path, specked)
    assert not picture[:40, :40].any()
    assert picture[55:125, 5:75].any()


def test_motion_fps_holds_the_traced_shape(tmp_path):
    frames, calls = drawn(tmp_path, sliding_box, frames=12, motion_fps=10, wobble=0.004)
    assert calls == [0, 3, 6, 9, 11]
    assert np.array_equal(frames[0], frames[2])
    assert not np.array_equal(frames[2], frames[3])


def test_a_made_layer_is_not_traced_again(tmp_path):
    drawn(tmp_path, building, frames=3)
    _, calls = drawn(tmp_path, building, frames=3)
    assert calls == []


def test_a_draft_and_a_final_trace_the_same_outline(tmp_path):
    def blob(frame):
        matte = np.zeros(GRID[::-1], np.uint8)
        cv2.fillPoly(
            matte,
            [np.array([[60, 640], [90, 250], [180, 120], [230, 300], [330, 640]])],
            255,
        )
        return matte

    more = {
        "offset": 0.02,
        "smooth": 0.004,
        "dash": 0.05,
        "gap": 0.03,
        "wobble": 0.006,
        "draw_to": 0.7,
    }
    [small], _ = drawn(tmp_path / "small", blob, size=(270, 480), **more)
    [large], _ = drawn(tmp_path / "large", blob, size=(1080, 1920), **more)
    shrunk = cv2.resize(large, (270, 480), interpolation=cv2.INTER_AREA)
    difference = np.abs(shrunk.astype(int) - small)
    assert difference.mean() < 1.5
    assert (difference > 128).sum() < 0.03 * (small > 0).sum()


def with_noisy_edges(matte, seed):
    random = np.random.default_rng(seed)
    grain = cv2.GaussianBlur(random.normal(size=matte.shape), (0, 0), 6)
    soft = cv2.GaussianBlur(matte.astype(float), (0, 0), 2.5)
    on_the_edge = (soft > 8) & (soft < 247)
    return (soft + 30 * grain / grain.std() * on_the_edge > 127).astype(np.uint8) * 255


def joined_but_for_frame(split_at):
    def matte(frame):
        parts = rectangle(60, 150, 160, 500) | rectangle(200, 250, 320, 420)
        if frame != split_at:
            parts |= rectangle(160, 300, 200, 310)
        return with_noisy_edges(parts, 3200 + frame)

    return matte


def test_after_a_short_split_the_start_is_back_on_the_main_body(tmp_path):
    frames, _ = drawn(tmp_path, joined_but_for_frame(3), frames=6, draw_to=0.05)
    starts = [bounds(picture > 127) for picture in frames]
    for after in (4, 5):
        assert starts[after] == pytest.approx(starts[2], abs=12)
    left_and_bottom = [0, 3]
    main_body_while_split = bounds(frames[3][:, :180] > 127)
    assert main_body_while_split[left_and_bottom] == pytest.approx(
        starts[2][left_and_bottom], abs=12
    )


def head_and_shoulders(frame):
    top = [12, 11, 8, 5, 3, 6, 9, 11, 5, 12][frame]
    matte = rectangle(100, top + 75, 260, top + 480)
    cv2.ellipse(matte, (180, top + 40), (35, 40), 0, 0, 360, 255, -1)
    return with_noisy_edges(matte, frame)


def test_a_head_that_grazes_the_top_only_gives_a_gap_there(tmp_path):
    frames, _ = drawn(tmp_path, head_and_shoulders, frames=10)
    for picture in frames:
        lit = picture > 127
        assert not lit[:4].any()
        assert lit[30:60, 140:150].any() and lit[30:60, 210:220].any()
        assert lit[455:500, 180].any()
    assert frames[0][8:18, 180].max() > 127
    assert frames[4][:18, 180].max() == 0


def test_a_line_near_the_border_is_hidden_and_shown_again_at_two_limits(tmp_path):
    tops = [20, 8, 2, 8, 20]

    def rising(frame):
        return rectangle(100, tops[frame], 260, 400)

    frames, _ = drawn(tmp_path, rising, frames=len(tops))
    shown = [bool(picture[:30, 180].any()) for picture in frames]
    assert shown == [True, True, False, False, True]


def test_a_base_just_above_the_bottom_stays_hidden(tmp_path):
    def base(frame):
        return with_noisy_edges(rectangle(80, 200, 280, 633), frame)

    frames, _ = drawn(tmp_path, base, frames=8)
    for picture in frames:
        lit = picture > 127
        assert not lit[620:, 100:260].any()
        assert lit[600, 70:90].any() and lit[600, 270:290].any()


def test_the_bends_of_the_wobble_are_counted_again_only_after_a_large_change():
    view = tracing.view_of((0, 0, 4000, 4000), (4000, 4000))
    follower = tracing.Follower("bottom", view, 4000, 100)

    def bends(side):
        corners = [[100, 100], [100 + side, 100], [100 + side, 100 + side]]
        ring = np.array([*corners, [100, 100 + side]], float)
        middle = ring.mean(axis=0)
        [line] = follower.lines(tracing.Shape([ring], np.stack([middle, middle])))
        return line.bends

    assert [bends(side) for side in (250, 350, 370, 390, 260, 250)] == [
        10,
        10,
        10,
        16,
        16,
        10,
    ]


def test_without_a_shot_it_goes_round_an_ellipse_at_the_point(tmp_path):
    on = effects.Canvas(WIDTH, HEIGHT, FPS, 0, 1 / FPS, tmp_path, 0, 1, "effect")
    use = effects.Use(
        effect="trace", **{"from": 0}, to=1 / FPS, settings={"around": {"at": AT}}
    )
    effects.filters(use, on)
    [picture] = layer_pictures(tmp_path)
    left, top, right, bottom = bounds(picture > 127)
    assert (left + right) / 2 == pytest.approx(AT[0] * WIDTH, abs=3)
    assert (top + bottom) / 2 == pytest.approx(AT[1] * HEIGHT, abs=3)


def test_an_effect_later_in_the_shot_asks_for_the_cut_out_of_the_whole_shot(folder):
    build(shot(), from_=0.5, to=1)
    assert "pmag cutouts c001 --start 0.5 --end 2 " in refusal()


def test_a_trace_shown_on_its_own_object_keeps_only_what_is_on_it(folder):
    pmag("set", "framing.default_mode=fit")
    outside_the_object = settings(colour="black", offset=0.04)
    build(shot(), effect=outside_the_object)
    save_cutouts(folder, *asked_range(refusal()), moving_box)
    whole = pictures()
    build(shot(), effect=outside_the_object | {"object": {"at": AT}})
    on_it = pictures()
    build(shot(), effect=outside_the_object | {"object": {"at": AT, "invert": True}})
    off_it = pictures()
    pmag("build", json.dumps({"clips": [shot()], "effects": []}))
    plain = pictures()
    for frame in (0, 15, 29):
        assert line_of(whole[frame], plain[frame]).any()
        assert not line_of(on_it[frame], plain[frame]).any()
        assert not line_of(off_it[frame], whole[frame]).any()


def two_parts_that_come_loose(frame):
    parts = rectangle(60, 150, 160, 500) | rectangle(200, 250, 300, 560)
    if frame != 3:
        parts |= rectangle(160, 300, 200, 310)
    return with_noisy_edges(parts, 1700 + frame)


def test_a_start_on_the_part_that_comes_loose_for_one_frame_stays_on_it(tmp_path):
    frames, _ = drawn(tmp_path, two_parts_that_come_loose, frames=6, draw_to=0.05)
    right_part = [bounds(picture[:, 180:] > 127) for picture in frames]
    for after in (4, 5):
        assert right_part[after] == pytest.approx(right_part[2], abs=12)


def test_a_render_names_every_missing_cut_out_at_once(folder):
    build(
        {"clip": "c001", "in": 1, "until": 0.5},
        {"clip": "c002", "in": 0.5, "until": 1.1},
        effect=settings(),
    )
    edit = json.loads(CliRunner().invoke(app, ["build"]).stdout)
    second = edit["effects"][0] | {"from": 0.6, "to": 1.0}
    pmag("build", json.dumps(edit | {"effects": [*edit["effects"], second]}))

    said = fails("render", "--draft")

    assert said.count("has no saved cut-out") == 2
    assert "pmag draft makes the missing cut-outs by itself." in said
