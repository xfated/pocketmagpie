import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import build_two_shots, cut, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import captions, render, timing, windows
from pocketmagpie.assemble import Clip, load_revision
from pocketmagpie.captions import Segment
from pocketmagpie.cli import app
from pocketmagpie.keys import Key
from pocketmagpie.proxies import make_proxies
from pocketmagpie.sound import mix
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions import Then

SIZE = 320 * 180
FIRST_LEVEL = 20


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 192)
    FolderSettings(presets={"draft": {"long_edge": 320}}).save(
        open_folder(made).state / "folder.json"
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        make_proxies(open_folder(made))
    return made


@pytest.fixture
def folder(tmp_path, trip, monkeypatch):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    cut(folder, {"look": {"preset": None}})
    build_two_shots(folder, monkeypatch)
    return folder


def run(*arguments):
    return CliRunner().invoke(app, list(arguments))


def shot(start=0, until=1, clip="c001", **more):
    return {"clip": clip, "in": start, "until": until, **more}


def levels(*clips):
    pmag("build", json.dumps({"clips": list(clips)}))
    [video] = pmag("render", "--draft")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "gray", "-f", "rawvideo")
    return np.frombuffer(raw, np.uint8).reshape(-1, SIZE).mean(axis=1)


def numbered(*frames):
    return [FIRST_LEVEL + frame for frame in frames]


def test_a_frozen_shot_shows_the_frame_at_in_and_the_shots_around_it_meet_it(folder):
    found = levels(shot(1, 0.5), shot("follow", 1, freeze=True), shot("follow", 1.5))
    expected = [
        *numbered(*range(30, 45)),
        *numbered(*[45] * 15),
        *numbered(*range(45, 60)),
    ]
    assert found == pytest.approx(expected, abs=1.5)


def test_a_reversed_shot_plays_the_frames_of_its_part_backwards(folder):
    found = levels(shot(1, 1, reverse=True), shot(0, 1.5))
    expected = [*numbered(*range(59, 29, -1)), *numbered(*range(15))]
    assert found == pytest.approx(expected, abs=1.5)


def test_a_reversed_shot_with_speed_skips_frames_and_a_long_one_is_made_in_pieces(
    folder,
):
    found = levels(shot(0, 1, speed=2, reverse=True))
    assert found == pytest.approx(numbered(*range(58, -1, -2)), abs=1.5)
    long = levels(shot(0, 3, reverse=True))
    assert long == pytest.approx(numbered(*range(89, -1, -1)), abs=1.5)
    made = {path.name for path in (folder.state / "cache/segments").glob("*.mp4")}
    pieces_of_the_long_shot = -(-90 // render.REVERSED_PIECE_FRAMES)
    assert len(made) == pieces_of_the_long_shot + 1


def test_a_reversed_shot_can_have_keyed_speed(folder):
    keys = [{"at": 0, "value": 1}, {"at": 1, "value": 2}]
    found = levels(shot(0, 1, speed=keys, reverse=True))
    steps = range(1, 31)
    expected = numbered(*[round(45 - (n + n**2 / 60)) for n in steps])
    assert found == pytest.approx(expected, abs=2)


def test_a_frozen_shot_stays_frozen_over_a_window_and_needs_no_spare_footage(folder):
    mix_window = {"transition": "mix", "length": 0.2}
    found = levels(
        shot(2.9, 0.5, freeze=True, then=mix_window), shot(2.9, 1, freeze=True)
    )
    assert found == pytest.approx(numbered(*[87] * 30), abs=1.5)


@pytest.mark.parametrize(
    ("clip", "problem"),
    [
        (shot(freeze=True, speed=1), "speed is not allowed with freeze"),
        (shot(freeze=True, sound=-6), "sound is not allowed with freeze"),
        (shot(freeze=True, reverse=True), "freeze and reverse can't be used together"),
        (shot(freeze="yes"), "valid boolean"),
        (shot(500, freeze=True), "a frozen shot's in can be at most"),
    ],
)
def test_freeze_and_reverse_are_refused_where_they_make_no_sense(folder, clip, problem):
    before = load_revision(folder)
    result = run("build", json.dumps({"clips": [clip]}))
    assert result.exit_code == 1, result.stdout
    assert load_revision(folder) == before
    assert problem in result.stderr


def test_both_are_saved_with_each_clip_and_printed_only_when_on(folder):
    pmag("build", json.dumps({"clips": [shot(1, 1)]}))
    [plain] = load_revision(folder).clips
    assert (plain.freeze, plain.reverse) == (False, False)
    assert "freeze" not in json.dumps(load_revision(folder).fingerprinted())
    assert "reverse" not in json.loads(run("build").stdout)["clips"][0]
    pmag(
        "build",
        json.dumps(
            {"clips": [shot(1, 1, reverse=True), shot(1, 2, clip="c002", freeze=True)]}
        ),
    )
    flipped, frozen = load_revision(folder).clips
    assert (flipped.reverse, frozen.freeze) == (True, True)
    shown = json.loads(run("build").stdout)["clips"]
    assert (shown[0]["reverse"], shown[1]["freeze"]) == (True, True)
    assert "freeze" in json.dumps(load_revision(folder).fingerprinted())


def test_edit_commands_refuse_a_frozen_shot(folder):
    pmag("build", json.dumps({"clips": [shot(1, 1, freeze=True)]}))
    for command in (["trim", "1", "--out", "-0.1"], ["speed", "1", "2"]):
        result = run("edit", *command)
        assert result.exit_code == 1
        assert "frozen" in result.stderr


def clip(**more):
    return Clip(slot=1, shot="s", file="x", **{"in": 1}, out=2, why="", **more)


def test_the_time_of_a_reversed_shot_runs_from_out_back_to_in():
    assert timing.seek(1, 0, 30, 30, False, 1) == 0
    assert timing.seek(1, 0, 30, 30, True, 1) == 0
    assert timing.seek(1, 0, 15, 30, True, 1) == pytest.approx(0.5)
    assert timing.seek(2, 10, 5, 30, True, 2) == pytest.approx(2 - 15 / 30 * 2)
    ramp = [Key(at=0, value=1), Key(at=1, value=3)]
    assert timing.seek(ramp, 0, 30, 30, True, 2) == pytest.approx(0)
    assert timing.retime(2, 0, 30, 30, True) == "PTS/2"
    text = timing.retime(ramp, 0, 30, 30, True)
    assert text.count("if(lt(T,") == 29


def after_in_reel(*clips):
    counts = [30] * len(clips)
    return windows.plan(list(clips), counts, 30, {"x": 10})


def test_spare_footage_for_a_window_is_checked_on_the_reversed_side():
    mix_window = Then(transition="mix", length=0.2)
    problems = after_in_reel(clip(reverse=True, then=mix_window), clip())[1]
    assert problems == []
    near_start = Clip(
        slot=1, shot="s", file="x", **{"in": 0.05}, out=1, why="", reverse=True
    ).model_copy(update={"then": mix_window})
    [problem] = after_in_reel(near_start, clip())[1]
    assert "more of x after shot 1" in problem
    near_end = clip(reverse=True).model_copy(update={"out": 10})
    [problem] = after_in_reel(clip(then=mix_window), near_end)[1]
    assert "more of x before shot 1" in problem
    room = clip(reverse=True).model_copy(update={"out": 9})
    assert after_in_reel(clip(then=mix_window), room)[1] == []
    assert after_in_reel(clip(freeze=True, then=mix_window), clip(freeze=True))[1] == []


def test_a_reversed_sound_plays_backwards_and_lands_with_its_picture(tmp_path):
    from test_sound import RATE, beep_file, beep_time

    source = beep_file(tmp_path / "beep.wav")
    start, first, end = 1, 0.5, 3.5
    inputs, chain = mix.clip_voice(
        source, 44100, start, 1, (first, end), 0, reverse=True
    )
    assert "areverse" in chain
    raw = run_tool(
        "ffmpeg",
        *inputs,
        "-af",
        ",".join(chain),
        "-ac",
        "1",
        "-ar",
        str(RATE),
        "-f",
        "f32le",
    )
    expected = first + (start + (end - first) - 2.05)
    assert beep_time(raw) == pytest.approx(expected, abs=0.01)


def test_captions_leave_out_frozen_and_reversed_shots():
    heard = {"x": [Segment(start=1.0, end=1.5, text="words")]}
    playing = [clip(), clip(reverse=True), clip(freeze=True)]
    found = captions.to_reel(playing, heard)
    assert [each.clip for each in found] == [1]


def test_a_move_keeps_its_reel_times_on_a_frozen_and_a_reversed_shot(folder):
    shrink = [{"at": 0, "value": 1}, {"at": 0.5, "value": 0.5, "ease": "hold"}]
    moves = [{"move": "frame", "settings": {"zoom": shrink}}]
    for frozen_or_reversed in ({"freeze": True}, {"reverse": True}):
        found = levels(shot(1, 1, moves=moves, **frozen_or_reversed))
        whole, shrunk = found[:15], found[15:]
        assert min(whole) > 2 * max(shrunk)
