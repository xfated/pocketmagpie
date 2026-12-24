import json

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, pmag
from test_insets import cached_cutout
from test_steady import (  # noqa: F401
    build,
    draft_frames,
    folder,
    needs_vidstab,
    scan_with_proxies,
    shaking_of,
    shot,
    traces,
)

from pocketmagpie import camera_hold, steady
from pocketmagpie.state import UserError
from pocketmagpie.steady import Held, transform_filter
from pocketmagpie.tools import run_tool

WIDTH, HEIGHT = 480, 360


def scene():
    speckled = np.random.default_rng(4).integers(0, 255, (90, 120), np.uint8)
    return cv2.resize(speckled, (WIDTH, HEIGHT), interpolation=cv2.INTER_CUBIC)


def seen_with(right=0.0, down=0.0, size=1.0, turn=0.0):
    move = cv2.getRotationMatrix2D((WIDTH / 2, HEIGHT / 2), turn, size)
    move[:, 2] += [right, down]
    return cv2.warpAffine(scene(), move, (WIDTH, HEIGHT), borderMode=cv2.BORDER_REFLECT)


@pytest.fixture(scope="module")
def shaking(shared_template, tmp_path_factory):
    def build(made):
        wide = made / "scene.png"
        cv2.imwrite(str(wide), scene())
        shake = "crop=320:240:'80+20*sin(n/7)':'60+15*cos(n/9)'"
        moving = ("-framerate", 30, "-loop", 1, "-i", wide, "-t", 3, "-vf", shake)
        ffmpeg(*moving, "-pix_fmt", "yuv420p", made / "shaking.mp4")
        wide.unlink()
        scan_with_proxies(made, tmp_path_factory.mktemp("home"))

    return shared_template("held", build)


def test_moves_say_how_far_each_picture_is_from_the_held_one():
    pictures = np.stack([seen_with(12, -7, 1.04, 2)] * 3)
    for right, down, turn, size in camera_hold.moves_from(scene(), pictures):
        assert (right, down) == pytest.approx((12, -7), abs=0.3)
        assert np.degrees(turn) == pytest.approx(-2, abs=0.1)
        assert size == pytest.approx(1.04, abs=0.003)


def test_a_picture_of_another_place_is_refused_with_a_fix():
    other = np.random.default_rng(9).integers(0, 255, (1, HEIGHT, WIDTH), np.uint8)
    with pytest.raises(UserError, match="hold a moment closer"):
        camera_hold.moves_from(scene(), other)


def test_a_picture_with_nothing_to_follow_is_refused_with_a_fix():
    black = np.zeros((1, HEIGHT, WIDTH), np.uint8)
    with pytest.raises(UserError, match="hold a moment closer"):
        camera_hold.moves_from(scene(), black)


def test_moves_are_written_at_the_size_of_the_picture_drawn_from_one(tmp_path):
    trace = tmp_path / "held.trf"
    moves = np.array([[10, -4, 0.5, 1], [0, 2, 0, 0.6]])
    camera_hold.write_moves(trace, moves, scale=3, enlarge=1.25)
    rows = [
        [float(part) for part in row.split()] for row in trace.read_text().splitlines()
    ]
    assert rows == [[1, -30, 12, 0.5, 20, 0], [2, 0, -6, 0, 52, 0]]


@needs_vidstab
@pytest.mark.parametrize("enlarge", [1, 1.2])
def test_vidstab_undoes_a_written_shift_turn_and_size(tmp_path, enlarge):
    moved = tmp_path / "moved.png"
    cv2.imwrite(str(moved), seen_with(24, -15, 1.15, 3))
    trace = tmp_path / "held.trf"
    pictures = cv2.cvtColor(cv2.imread(str(moved)), cv2.COLOR_BGR2GRAY)[None]
    camera_hold.write_moves(
        trace, camera_hold.moves_from(scene(), pictures), 1, enlarge
    )
    undo = transform_filter(Held(hold=0, enlarge=enlarge), 30, trace)
    raw = run_tool(
        "ffmpeg",
        *("-i", moved, "-vf", f"format=yuv444p,{undo}"),
        *("-pix_fmt", "gray", "-f", "rawvideo"),
        allow_stills=True,
    )
    undone = np.frombuffer(raw, np.uint8).reshape(HEIGHT, WIDTH).astype(float)
    inside = np.s_[60:-60, 60:-60]
    assert np.abs(undone - seen_with(size=enlarge))[inside].mean() < 6
    assert (
        np.abs(seen_with(24, -15, 1.15, 3).astype(float) - scene())[inside].mean() > 30
    )


@needs_vidstab
def test_a_held_shot_stands_still(folder):  # noqa: F811
    build([shot(2)])
    plain = draft_frames()
    build([shot(2, steady={"hold": 0.5, "enlarge": 1.1})])
    held = draft_frames()
    assert len(held) == len(plain) == 60
    assert shaking_of(held) < 0.3 * shaking_of(plain)
    assert len(traces(folder)) == 1


@needs_vidstab
def test_two_parts_held_at_one_moment_show_the_same_place(folder):  # noqa: F811
    camera = {"hold": 1.0, "enlarge": 1.1}
    build([shot(1, steady=camera), shot(2, start=2, steady=camera)])
    shown = draft_frames()
    build([shot(1), shot(2, start=2)])
    plain = draft_frames()
    assert (
        np.abs(shown[10] - shown[40]).mean()
        < 0.4 * np.abs(plain[10] - plain[40]).mean()
    )


def test_the_held_picture_and_how_much_it_is_enlarged_make_another_trace(tmp_path):
    named = (tmp_path, "f", "0", steady.Reading(0, 30), 1, 30, "", False)
    pictures = [
        steady.HeldPicture(at, (320, 240), enlarge)
        for at, enlarge in [("1", 1), ("2", 1), ("1", 1.2)]
    ]
    made = {steady.trace_path(*named, each) for each in [None, *pictures]}
    assert len(made) == 4


def held_person(folder, cut=(0, 2), **more):  # noqa: F811
    def middle_of_the_held_picture(cut_frame):
        frame = cut_frame + round(cut[0] * 30)
        right, down = -20 * np.sin(frame / 7), 15 * (1 - np.cos(frame / 9))
        rows, columns = np.mgrid[:240, :320]
        return (abs(columns - 160 - right) < 30) & (abs(rows - 120 - down) < 30)

    area = middle_of_the_held_picture
    cached_cutout(
        folder,
        (0.5, 0.5),
        area,
        start=cut[0],
        end=cut[1],
        clip="c001",
        shape=(240, 320),
    )
    camera = {"hold": 0, "enlarge": 1.2}
    person = {"at": [0.5, 0.5], "lands": 0}
    return {
        "clip": "c001",
        "in": 0,
        "from": 0,
        "to": 2,
        "window": True,
        "box": {"x": 0.5, "y": 0.5, "width": 1, "height": 1},
        "steady": camera,
        "fill": "white",
        "matte": {"matte": "subject", "settings": {"pieces": [person]}},
    } | more


@needs_vidstab
def test_a_cut_out_stays_on_a_held_person_also_over_a_cut(folder):  # noqa: F811
    clone = held_person(folder)
    shots = [shot(1, start=1), shot(2, start=2)]
    pmag("build", json.dumps({"clips": shots}))
    plain = draft_frames()
    pmag("build", json.dumps({"clips": shots, "insets": [clone]}))
    painted = draft_frames() - plain > 60
    height, width = painted.shape[1:]
    for number in range(1, 59, 6):
        rows, columns = np.nonzero(painted[number])
        assert np.median(columns) == pytest.approx(width / 2, abs=width / 40), number
        assert np.median(rows) == pytest.approx(height / 2, abs=height / 40), number


@needs_vidstab
def test_the_shadow_of_a_held_person_starts_at_their_feet(folder):  # noqa: F811
    falls = {"x": 0, "y": 0.5, "fade": 0}
    white = {"colour": "white", "size": 0, "opacity": 1, "ground": falls}
    shots = [shot(1, start=1), shot(2, start=2)]
    pmag("build", json.dumps({"clips": shots, "insets": [held_person(folder)]}))
    plain = draft_frames()
    clone = held_person(folder, shadow=white)
    pmag("build", json.dumps({"clips": shots, "insets": [clone]}))
    shaded = draft_frames() - plain > 60
    height, width = shaded.shape[1:]
    person = 60 * 1.2 * height / 240
    feet = height / 2 + person / 2
    for number in range(1, 59, 6):
        rows, columns = np.nonzero(shaded[number])
        middle = (columns.min() + columns.max()) / 2
        assert middle == pytest.approx(width / 2, abs=width / 40), number
        assert rows.min() == pytest.approx(feet, abs=height / 40), number
        assert rows.max() == pytest.approx(feet + person / 2, abs=height / 30), number


@needs_vidstab
def test_a_cut_out_stays_on_a_held_person_of_a_slow_inset(folder):  # noqa: F811
    clone = held_person(folder, cut=(1, 2.033333), **{"in": 1}, speed=0.5)
    shots = [shot(1, start=1), shot(2, start=2)]
    pmag("build", json.dumps({"clips": shots}))
    plain = draft_frames()
    pmag("build", json.dumps({"clips": shots, "insets": [clone]}))
    painted = draft_frames() - plain > 60
    height, width = painted.shape[1:]
    # The matte is cut from the clip's own pictures, so it trails a made one: up to 4 px,
    # against 13 px when each matte frame got the move of an earlier one.
    for number in range(1, 59, 3):
        rows, columns = np.nonzero(painted[number])
        assert np.median(columns) == pytest.approx(width / 2, abs=4), number
        assert np.median(rows) == pytest.approx(height / 2, abs=4), number
