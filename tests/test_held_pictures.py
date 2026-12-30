import json
import shutil

import pytest
from helpers import ffmpeg, pmag, skip_measuring_loudness, song_and_lengths
from test_gifs import SMOOTHED, near, pixel, scanned_with_proxies
from test_steady import needs_vidstab

from pocketmagpie import held_pictures, render
from pocketmagpie.state import open_folder

ORANGE, BLUE, GREEN = (180, 90, 40), (40, 120, 200), (60, 160, 70)
EVEN = "N"
BLUE_HELD_FROM_1_TO_4_SECONDS = "if(lt(N,31),N,N+89)"
KEYFRAME_AFTER_THE_HOLD = ["-force_key_frames", "4"]


def orange_blue_green(path, frame_times, *options):
    sources = []
    for (red, green, blue), frames in [(ORANGE, 30), (BLUE, 1), (GREEN, 60)]:
        picture = f"color=c=0x{red:02x}{green:02x}{blue:02x}:s=320x180:r=30"
        sources += ["-f", "lavfi", "-i", f"{picture},trim=end_frame={frames}"]
    timed = f"concat=n=3,settb=1/30,setpts='{frame_times}'"
    timed += ",scale=out_color_matrix=bt709,format=yuv420p"
    encoded = ["-c:v", "libx264", "-bf", "3", "-b_strategy", "0", *options]
    exact = ["-fps_mode", "passthrough", "-enc_time_base", "1/30"]
    tagged = [
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
    ]
    ffmpeg(*sources, "-filter_complex", timed, *encoded, *exact, *tagged, path)
    return path


@pytest.fixture(scope="module")
def screen(shared_template):
    def build(made):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            patch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
            folder = open_folder(made)
            held = BLUE_HELD_FROM_1_TO_4_SECONDS
            orange_blue_green(made / "screen.mp4", held, *KEYFRAME_AFTER_THE_HOLD)
            scanned_with_proxies(folder)
            song_and_lengths(folder)

    return shared_template("held_pictures", build)


@pytest.fixture
def folder(tmp_path, screen, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    skip_measuring_loudness(monkeypatch)
    return open_folder(shutil.copytree(screen, tmp_path / "Trip"))


@pytest.mark.parametrize(
    ("final", "extra"),
    [
        (False, {}),
        (True, {}),
        (True, {"speed": 0.5}),
        (True, {"speed": [{"at": 0, "value": 2}, {"at": 1, "value": 0.5}]}),
        (True, {"freeze": True}),
        (True, {"reverse": True}),
        pytest.param(True, {"steady": SMOOTHED}, marks=needs_vidstab),
    ],
    ids=[
        "plain draft",
        "plain",
        "slow",
        "keyed speed",
        "frozen",
        "reversed",
        "smoothed",
    ],
)
def test_a_shot_that_starts_in_a_held_picture_shows_it(folder, final, extra):
    shot = {"clip": "c001", "in": 2, "until": 1} | extra
    pmag("build", json.dumps({"clips": [shot]}))
    [video] = render.render(folder, final=final).files
    assert pixel(video, at=0) == near(BLUE)
    assert pixel(video, at=0.4) == near(BLUE)


@pytest.mark.parametrize(
    ("name", "late"), [("uneven.mov", 0), ("uneven.mkv", 0), ("uneven.mkv", 60)]
)
def test_only_a_start_in_a_held_picture_counts(tmp_path, name, late):
    offset = ["-output_ts_offset", late]
    held = BLUE_HELD_FROM_1_TO_4_SECONDS
    clip = orange_blue_green(tmp_path / name, held, *offset)
    counted = {
        start: held_pictures.held_start(clip, start)
        for start in (0.51, 1.02, 3.98, 4.51, 5.99)
    }
    since = {start: found and found.held_since for start, found in counted.items()}
    assert since == {
        0.51: None,
        1.02: pytest.approx(1, abs=0.01),
        3.98: pytest.approx(1, abs=0.01),
        4.51: None,
        5.99: None,
    }


@pytest.mark.parametrize("name", ["even.mp4", "even.mkv"])
def test_an_even_clip_is_read_as_before(tmp_path, name):
    clip = orange_blue_green(tmp_path / name, EVEN)
    assert held_pictures.held_start(clip, 1.01) is None


def test_a_replaced_clip_is_read_again(tmp_path):
    clip = orange_blue_green(tmp_path / "clip.mp4", EVEN)
    assert held_pictures.held_start(clip, 2) is None
    clip.unlink()
    orange_blue_green(clip, BLUE_HELD_FROM_1_TO_4_SECONDS)
    assert held_pictures.held_start(clip, 2)


def test_each_source_of_a_joined_window_gets_its_own_start():
    held = held_pictures.HeldStart(jump_to=0, held_since=1, start=2, repeat_every=1)
    [_, graph] = held_pictures.with_held_starts(
        ["-filter_complex", "[0:V:0]null[a];[1:V:0]null[b]"], [None, held]
    )
    assert (
        graph
        == f"[0:V:0]null[a];[1:V:0]{held.shown_from_the_start(repeated=False)}null[b]"
    )


@pytest.mark.parametrize(
    ("in_sixtieths", "start"),
    [("if(lt(N,60),N,2*N-60)", 2.01), ("if(lt(N,60),2*N,N+60)", 1.81)],
    ids=["after faster", "before faster"],
)
def test_a_slower_part_of_a_clip_holds_no_pictures(tmp_path, in_sixtieths, start):
    clip = tmp_path / "mixed.mp4"
    source = ["-f", "lavfi", "-i", "testsrc=s=320x180:r=60,trim=end_frame=120"]
    exact = ["-fps_mode", "passthrough", "-enc_time_base", "1/60"]
    ffmpeg(*source, "-vf", f"settb=1/60,setpts='{in_sixtieths}'", *exact, clip)
    assert held_pictures.held_start(clip, start) is None


def test_a_picture_among_long_holds_counts(tmp_path):
    three_at_once_then_one_a_second = "if(lt(N,3),N,N*30)"
    clip = orange_blue_green(tmp_path / "slides.mp4", three_at_once_then_one_a_second)
    assert held_pictures.held_start(clip, 30.5).held_since == pytest.approx(30)
