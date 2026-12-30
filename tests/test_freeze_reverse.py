import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import cut, ffmpeg, make_trip, pmag, prepare_two_shots
from test_sound import RATE, beep_file, beep_time
from typer.testing import CliRunner

from pocketmagpie import captions, render, sheets, timing, windows
from pocketmagpie.analyse import analyse, load_shots
from pocketmagpie.assemble import Clip, load_revision, output_fps
from pocketmagpie.captions import Segment
from pocketmagpie.cli import app
from pocketmagpie.keys import Key
from pocketmagpie.project import project_settings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library, scan
from pocketmagpie.sound import mix
from pocketmagpie.state import FolderSettings, open_folder
from pocketmagpie.tools import run_tool
from pocketmagpie.transitions import Then

SIZE = 320 * 180
FIRST_LEVEL = 20


@pytest.fixture(scope="module")
def trip(shared_template, tmp_path_factory):
    def build(made):
        make_trip(made, 192)
        FolderSettings(presets={"draft": {"long_edge": 320}}).save(
            open_folder(made).state / "folder.json"
        )
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(open_folder(made))
            prepare_two_shots(
                made, lambda folder: cut(folder, {"look": {"preset": None}})
            )

    return shared_template("freeze_reverse", build)


@pytest.fixture
def folder(tmp_path, trip):
    return open_folder(shutil.copytree(trip, tmp_path / "Trip"))


def run(*arguments):
    return CliRunner().invoke(app, list(arguments))


def shot(start=0, until=1, clip="c001", **more):
    return {"clip": clip, "in": start, "until": until, **more}


def levels(*clips):
    pmag("build", json.dumps({"clips": list(clips)}))
    [video] = pmag("render", "--draft")["files"]
    # ffmpeg 9.1 can turn a picture tagged bt709 into gray a few levels low, though its
    # luma is right, so the tag is dropped before the conversion.
    gray = ["-vf", "setparams=colorspace=unknown", "-pix_fmt", "gray"]
    raw = run_tool("ffmpeg", "-i", Path(video), *gray, "-f", "rawvideo")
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


def made_clip(**more):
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
    problems = after_in_reel(made_clip(reverse=True, then=mix_window), made_clip())[1]
    assert problems == []
    near_start = Clip(
        slot=1, shot="s", file="x", **{"in": 0.05}, out=1, why="", reverse=True
    ).model_copy(update={"then": mix_window})
    [problem] = after_in_reel(near_start, made_clip())[1]
    assert "more of x after shot 1" in problem
    near_end = made_clip(reverse=True).model_copy(update={"out": 10})
    [problem] = after_in_reel(made_clip(then=mix_window), near_end)[1]
    assert "more of x before shot 1" in problem
    room = made_clip(reverse=True).model_copy(update={"out": 9})
    assert after_in_reel(made_clip(then=mix_window), room)[1] == []
    assert (
        after_in_reel(made_clip(freeze=True, then=mix_window), made_clip(freeze=True))[
            1
        ]
        == []
    )


@pytest.mark.parametrize("clean", [None, 12])
@pytest.mark.parametrize("speed", [1, 0.5, 2])
def test_reversed_sound_lands_with_its_picture_with_or_without_clean(
    tmp_path, speed, clean
):
    source = beep_file(tmp_path / "beep.wav")
    start, first, footage = 1, 0.5, 3
    inputs, chain = mix.clip_voice(
        source, 44100, start, speed, (first, first + footage / speed), 0, clean, True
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
    expected = first + (start + footage - 2.05) / speed
    assert beep_time(raw) == pytest.approx(expected, abs=0.003)


@pytest.mark.parametrize("second", [1.0, 2.9])
def test_the_grade_sheet_shows_the_frozen_frame(folder, monkeypatch, second):
    pmag("build", json.dumps({"clips": [shot(second, 1, freeze=True)]}))
    times = []
    monkeypatch.setattr(
        sheets, "first_frame", lambda video, time, options, size: times.append(time)
    )
    cut = load_revision(folder)
    [planned, *_] = sheets.planned_sizes(folder, final=False)
    files = {file.id: file for file in sheets.clips(folder)}
    clip = cut.clips[0]
    sheets.clip_frame(folder, cut, planned, clip, files[clip.file], (320, 180))
    assert times == [second]


def test_a_pinned_frozen_shot_near_the_end_of_its_file_survives_assemble(folder):
    last = max(file.video.duration for file in sheets.clips(folder) if file.video)
    pmag("build", json.dumps({"clips": [shot(last - 0.05, 1, freeze=True)]}))
    pmag("edit", "pin", 1)
    pmag("assemble")
    [kept] = [clip for clip in load_revision(folder).clips if clip.pinned]
    assert kept.freeze


def test_captions_leave_out_frozen_and_reversed_shots():
    heard = {"x": [Segment(start=1.0, end=1.5, text="words")]}
    playing = [made_clip(), made_clip(reverse=True), made_clip(freeze=True)]
    found = captions.to_reel(playing, heard)
    assert [each.clip for each in found] == [1]


@pytest.fixture
def photo(folder):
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
    make_proxies(folder)
    analyse(folder)
    [file] = [each for each in library(folder).files if each.kind == "photo"]
    return file


def test_a_photo_shot_is_held_for_its_whole_length_with_a_move(folder, photo):
    zoom = {
        "move": "frame",
        "settings": {"zoom": [{"at": 1, "value": 1}, {"at": 3, "value": 1.4}]},
    }
    found = levels(shot(0, 1), shot(0, 4, clip=photo.clip, moves=[zoom]))
    assert len(found) == 120
    assert found[30:].min() > 60


def test_a_photo_shot_and_inset_are_held_at_24_fps_whatever_in_says(folder, photo):
    film = {"aspect": "16:9", "long_edge": 320, "fps": 24, "bitrate_mbps": 1}
    film["max_upscale"] = 1.5
    FolderSettings(
        presets={"formats": {"film": film}, "defaults": {"formats": ["film"]}}
    ).save(folder.state / "folder.json")
    box = {"x": 0.5, "y": 0.5, "width": 0.5, "height": 0.5}
    inset = {"clip": photo.clip, "in": 0.5, "from": 0.2, "to": 0.8, "box": box}
    plan = {"clips": [shot(0, 1), shot(0.5, 2, clip=photo.clip)], "insets": [inset]}
    pmag("build", json.dumps(plan))
    assert output_fps(folder, project_settings(folder)) == 24
    cut = load_revision(folder)
    [held] = [clip for clip in cut.clips if clip.file == photo.id]
    [held_inset] = cut.insets
    assert (held.in_, held.freeze, held_inset.in_, held_inset.freeze) == (
        0,
        True,
        0,
        True,
    )


@pytest.mark.parametrize("more", [{"speed": 2}, {"sound": -6}, {"voices": "out"}])
def test_a_photo_shot_refuses_what_needs_moving_pictures_or_sound(folder, photo, more):
    result = run("build", json.dumps({"clips": [shot(0, 1, clip=photo.clip, **more)]}))
    assert result.exit_code == 1, result.stdout
    assert "is a photo" in result.stderr


def test_swapping_a_photo_in_drops_the_sound_of_the_shot_it_replaces(folder, photo):
    pmag(
        "build",
        json.dumps({"clips": [shot(0, 1), shot(0, 1.5, clip="c002", sound=-6)]}),
    )
    [chosen] = [each.id for each in load_shots(folder).shots if each.file == photo.id]
    pmag("edit", "swap", 2, chosen)
    swapped = load_revision(folder).clips[1]
    assert (swapped.freeze, swapped.sound, swapped.clean, swapped.low_cut) == (
        True,
        None,
        None,
        None,
    )
    pmag("render", "--draft")


def test_captions_leave_photos_out_of_what_they_transcribe(folder, photo):
    pmag("build", json.dumps({"clips": [shot(0, 1), shot(0, 2, clip=photo.clip)]}))
    found = captions._cut_files(folder, load_revision(folder).clips)
    assert photo.id not in found


@pytest.mark.parametrize(
    ("setting", "earlier"),
    [("must_include", None), ("hero_shots", None), ("must_include", "ratings.{}=5")],
)
def test_a_photo_shot_cannot_be_asked_for_from_automatic_assembly(
    folder, photo, setting, earlier
):
    [chosen] = [each.id for each in load_shots(folder).shots if each.file == photo.id]
    if earlier:
        assert run("set", earlier.format(chosen)).exit_code == 0
    result = run("set", f"{setting}={chosen}")
    assert result.exit_code == 1, result.stdout
    assert f"{chosen} is from a photo" in result.stderr
    assert "pmag build" in result.stderr
