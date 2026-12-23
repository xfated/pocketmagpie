import json
import shutil
from pathlib import Path

import cv2
import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import analyse
from pocketmagpie.analyse import Features, Scores, best_windows
from pocketmagpie.cli import app
from pocketmagpie.framing import Subject
from pocketmagpie.motion import (
    Boundary,
    MotionStep,
    Segment,
    boundaries_of,
    movement_of,
    second_steps,
    segments_of,
    step_move,
    subject_path,
    window_edges,
)
from pocketmagpie.scan import library, scan
from pocketmagpie.state import MotionSettings, open_folder
from tests.test_analyse import clip

FIXTURES = Path(__file__).parent / "synthetic"
SETTINGS = MotionSettings()
cv2.setNumThreads(1)  # Its threads crash in the processes that mutmut forks.


def wall():
    texture = np.random.default_rng(1).integers(0, 230, (60, 100), np.uint8)
    return cv2.resize(texture, (1600, 960), interpolation=cv2.INTER_NEAREST)


def seen(place):
    scene = wall()
    return np.stack([place(scene, n) for n in range(10)])


def slid(across, down):
    return lambda scene, n: scene[
        200 + down * n : 380 + down * n, 300 + across * n : 620 + across * n
    ]


def zoomed(factor):
    def place(scene, n):
        width, height = round(320 / factor**n), round(180 / factor**n)
        left, top = 460 - width // 2, 290 - height // 2
        crop = scene[top : top + height, left : left + width]
        return cv2.resize(crop, (320, 180), interpolation=cv2.INTER_AREA)

    return place


def moves_of(frames):
    tracks = analyse.track(frames)
    rates = analyse._rates(tracks, 10, 320)
    return [step_move(step, SETTINGS) for step in second_steps(rates, 0)]


def step(start, move):
    numbers = {
        "static": (0, 0, 0, 0),
        "pan_right": (-0.2, 0, 0, 0),
        "pan_left": (0.2, 0, 0, 0),
        "tilt_up": (0, 0.2, 0, 0),
        "tilt_down": (0, -0.2, 0, 0),
        "push_in": (0, 0, 0.3, 0),
        "pull_out": (0, 0, -0.3, 0),
        "jolt": (0, 0, 0, 0.5),
    }[move]
    return MotionStep(start=start, **dict(zip(("dx", "dy", "zoom", "jitter"), numbers)))


@pytest.mark.parametrize(
    ("place", "expected"),
    [
        (slid(0, 0), "static"),
        (slid(6, 0), "pan_right"),
        (slid(-6, 0), "pan_left"),
        (slid(0, 6), "tilt_down"),
        (slid(0, -6), "tilt_up"),
        (zoomed(1.03), "push_in"),
        (zoomed(1 / 1.03), "pull_out"),
        (lambda scene, n: slid(8 * (n % 2), 0)(scene, 1), "jolt"),
    ],
)
def test_the_picture_moving_the_other_way_names_the_camera_move(place, expected):
    assert set(moves_of(seen(place))) == {expected}


def test_a_second_of_frames_makes_two_half_second_steps():
    rates = np.tile([0.1, 0.0, 0.0], (9, 1))
    first, second = second_steps(rates, 3)
    assert (first.start, second.start) == (3, 3.5)
    assert first.dx == second.dx == 0.1
    assert [s.start for s in second_steps(rates[:1], 0)] == [0]
    assert second_steps(rates[:0], 2)[0].dx == 0


def test_a_pan_can_be_a_jolt_only_when_the_slide_changes_between_frames():
    steady = np.tile([0.3, 0, 0], (8, 1))
    shaky = np.array([[0.3 * (n % 2), 0, 0] for n in range(8)])
    assert second_steps(steady, 0)[0].jitter == 0
    assert second_steps(shaky, 0)[0].jitter > SETTINGS.jolt


def test_the_largest_ratio_to_its_setting_decides_the_move():
    mixed = MotionStep(start=0, dx=0.1, dy=-0.06, zoom=0.2, jitter=0)
    assert step_move(mixed, SETTINGS) == "push_in"
    assert step_move(mixed, SETTINGS.model_copy(update={"zoom": 1})) == "pan_left"
    slow = MotionStep(start=0, dx=0.049, dy=0, zoom=0.049, jitter=0.149)
    assert step_move(slow, SETTINGS) == "static"
    edge = MotionStep(start=0, dx=0, dy=0, zoom=0, jitter=0.15)
    assert step_move(edge, SETTINGS) == "jolt"


def test_steps_in_a_row_with_one_move_are_a_segment_and_a_change_is_a_boundary():
    steps = [step(0, "static"), step(0.5, "static"), step(1, "pan_right")]
    steps += [step(1.5, "pan_right"), step(2, "static")]
    found = segments_of(steps, SETTINGS, 0, 2.5)
    assert found == [
        Segment(start=0, end=1, move="static"),
        Segment(start=1, end=2, move="pan_right"),
        Segment(start=2, end=2.5, move="static"),
    ]
    assert boundaries_of(found) == [
        Boundary(at=1, **{"from": "static"}, to="pan_right"),
        Boundary(at=2, **{"from": "pan_right"}, to="static"),
    ]
    assert segments_of(steps, SETTINGS, 0.25, 2.25)[0].start == 0.25
    assert segments_of(steps, SETTINGS, 0.25, 2.25)[-1].end == 2.25


def test_a_window_gets_the_moves_of_its_first_and_last_step():
    steps = [step(n / 2, "static") for n in range(8)]
    steps[2], steps[3], steps[7] = (
        step(1, "pan_right"),
        step(1.5, "push_in"),
        step(3.5, "jolt"),
    )
    assert window_edges(steps, 1, 3, SETTINGS) == ("pan_right", "static")
    assert window_edges(steps, 0, 4, SETTINGS) == ("static", "jolt")
    assert window_edges([], 0, 4, SETTINGS) == (None, None)


def test_best_windows_record_entry_and_exit():
    steps = [step(n / 2, "static") for n in range(8)]
    steps[0], steps[7] = step(0, "tilt_up"), step(3.5, "pull_out")
    quality = Features(
        seconds=[Scores(steadiness=1, sharpness=1, exposure=1, motion=0)] * 4,
        length=4,
        subjects=[],
        tones=[],
        steps=steps,
    )
    [shot] = best_windows(clip(4), quality, SETTINGS)
    assert (shot.entry, shot.exit) == ("tilt_up", "pull_out")


def moved(seconds):
    path = subject_path(seconds, SETTINGS)
    return path and path.subject


def person(left, top, width=0.2, height=0.4):
    return Subject(kind="person", box=(left, top, width, height))


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        ([[person(0.1, 0.3)], [person(0.3, 0.3)], [person(0.5, 0.3)]], "right"),
        ([[person(0.6, 0.3)], [person(0.4, 0.3)], [person(0.2, 0.3)]], "left"),
        ([[person(0.4, 0.1)], [person(0.4, 0.5)]], "down"),
        ([[person(0.4, 0.5)], [person(0.4, 0.1)]], "up"),
        ([[person(0.4, 0.3, 0.1, 0.2)], [person(0.35, 0.2, 0.2, 0.4)]], "closer"),
        ([[person(0.35, 0.2, 0.2, 0.4)], [person(0.4, 0.3, 0.1, 0.2)]], "away"),
        ([[person(0.4, 0.3)], [person(0.42, 0.3)]], "still"),
        ([[person(0.1, 0.4)], [person(0.4, 0.4, 0.3, 0.2)]], "right"),
    ],
)
def test_the_subject_moves_across_the_frame_or_closer(seconds, expected):
    assert moved(seconds) == expected


def test_the_subject_is_a_person_first_the_largest_one_and_must_be_there_half_the_time():
    thing = Subject(kind="object", box=(0.0, 0.0, 0.9, 0.9))
    small, big = person(0.1, 0.1, 0.1, 0.2), person(0.6, 0.1, 0.3, 0.5)
    assert moved([[thing, small, big], [thing, big]]) == "still"
    assert moved([[thing], [thing]]) == "still"
    assert moved([[big], [], []]) is None
    assert moved([[big], [], [big]]) == "still"
    assert moved([[big]]) is None
    assert moved([[], []]) is None
    assert moved([]) is None


def test_the_path_follows_one_box_and_is_unknown_when_it_jumps_to_another():
    ann, bob = person(0.1, 0.3), person(0.7, 0.3, 0.2, 0.45)
    face = person(0.15, 0.3, 0.08, 0.1)
    walked = [[bob, ann], [person(0.65, 0.3), person(0.1, 0.3, 0.25, 0.5)]]
    assert subject_path(walked, SETTINGS).model_dump(exclude_none=True) == {
        "subject": "still",
        "from": (0.8, 0.5),
        "to": (0.8, 0.5),
    }
    assert moved([[ann, face], [person(0.5, 0.3)]]) == "right"
    assert moved([[bob], [ann, person(0.4, 0.3)]]) is None
    assert moved([[ann], [face]]) is None
    car = Subject(kind="object", box=(0.0, 0.4, 0.2, 0.2))
    sign = Subject(kind="object", box=(0.8, 0.4, 0.2, 0.2))
    assert moved([[car], [sign]]) is None


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    shutil.copy(FIXTURES / "two_scenes.mp4", folder.root)
    scan(folder)
    return folder


def pmag(*args):
    return CliRunner().invoke(app, args)


def test_the_motion_of_a_clip_is_measured_once_and_the_settings_decide_its_moves(
    folder, monkeypatch
):
    assert "Fix: pmag proxies" in pmag("motion", "c001").stderr
    pmag("proxies")
    result = pmag("motion", "c001", "--steps", "--json")
    assert result.exit_code == 0, result.stderr
    found = json.loads(result.stdout)
    assert [s["start"] for s in found["steps"]] == [n / 2 for n in range(12)]
    assert found["segments"][0]["start"] == 0
    assert found["segments"][-1]["end"] == pytest.approx(6, abs=0.1)
    assert found["subject"] is None or found["subject"] == "still"
    monkeypatch.setattr(analyse, "track", lambda *_: pytest.fail("measured again"))
    assert pmag("set-folder", "motion.pan=100", "motion.zoom=100").exit_code == 0
    assert pmag("set-folder", "motion.jolt=100").exit_code == 0
    still = json.loads(pmag("motion", "c001", "--json").stdout)
    assert [(s["start"], s["move"]) for s in still["segments"]] == [(0, "static")]
    assert still["boundaries"] == [] and still["steps"] is None
    text = pmag("motion", "c001", "--start", "1", "--end", "2").stdout.splitlines()
    assert text[0].startswith("Folder: ")
    assert text[1] == "1-2 s  static"
    assert text[-1].startswith("Subject: ")
    assert "isn't a clip" in pmag("motion", "c099").stderr
    assert "no motion" in pmag("motion", "c001", "--start", "9").stderr


def test_only_pictures_taken_inside_the_span_tell_the_subjects_path():
    walks_then_turns = [[person(left, 0.3)] for left in (0.0, 0.2, 0.5, 0.2, 0.0)]

    def movement(start, end):
        return movement_of([], walks_then_turns, SETTINGS, start, end)

    assert movement(1.2, 3.2).subject == "right"
    assert movement(3, 5).subject == "left"
    assert movement(2.1, 3.1) is None


def listed():
    result = pmag("moments", "list", "--json")
    assert result.exit_code == 0, (result.stderr, result.exception)
    return json.loads(result.stdout)["moments"]


def forbid_media(patch):
    for name in ("run_tool", "find_subjects_in"):
        patch.setattr(analyse, name, lambda *_: pytest.fail("read media"))


def test_moments_show_the_saved_movement_and_never_measure(folder, monkeypatch):
    add = ["moments", "add", "c001", "--start", "0", "--end", "3", "--tags", "walk"]
    assert pmag(*add, "Someone walks").exit_code == 0
    pmag("proxies")
    with monkeypatch.context() as patch:
        forbid_media(patch)
        assert "movement" not in listed()[0]
    file = library(folder).files[0]
    features = analyse.clip_features(folder, file)
    features.subjects = [[] for _ in features.subjects]
    features.save(analyse._features_path(folder, file))
    assert listed()[0]["movement"] == {"camera": ["static", "static"]}
    assert "(camera static)" in pmag("moments", "list").stdout
    walking = [[person(n / 10, 0.3)] for n in range(len(features.subjects))]
    features.subjects = walking
    features.save(analyse._features_path(folder, file))
    forbid_media(monkeypatch)
    assert listed()[0]["movement"] == {
        "subject": "right",
        "from": [0.1, 0.5],
        "to": [0.3, 0.5],
        "camera": ["static", "static"],
    }
    assert "(subject right, camera static)" in pmag("moments", "list").stdout
    assert json.loads(pmag("motion", "c001", "--end", "3", "--json").stdout)["to"] == [
        0.3,
        0.5,
    ]
    analyse._features_path(folder, file).write_text("{")
    assert "movement" not in listed()[0]
