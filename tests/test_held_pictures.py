import json

import pytest
from helpers import ffmpeg, pmag, song_and_lengths
from test_gifs import SMOOTHED, near, pixel
from test_steady import needs_vidstab

from pocketmagpie import render
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder

ORANGE, BLUE, GREEN = (180, 90, 40), (40, 120, 200), (60, 160, 70)
EVEN = "N"
BLUE_HELD_FROM_1_TO_4_SECONDS = "if(lt(N,31),N,N+89)"


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def orange_blue_green(path, frame_times, blue_frames):
    sources = []
    for (red, green, blue), frames in [(ORANGE, 30), (BLUE, blue_frames), (GREEN, 60)]:
        picture = f"color=c=0x{red:02x}{green:02x}{blue:02x}:s=320x180:r=30"
        sources += ["-f", "lavfi", "-i", f"{picture},trim=end_frame={frames}"]
    timed = f"concat=n=3,settb=1/30,setpts='{frame_times}'"
    timed += ",scale=out_color_matrix=bt709,format=yuv420p"
    encoded = ["-c:v", "libx264", "-bf", "3", "-b_strategy", "0"]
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


def rendered(folder, final, **shot):
    scan(folder)
    make_proxies(folder)
    song_and_lengths(folder)
    pmag("build", json.dumps({"clips": [{"clip": "c001", **shot}]}))
    [path] = render.render(folder, final=final).files
    return path


@pytest.mark.parametrize("final", [False, True], ids=["draft", "final"])
@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"speed": 2},
        {"freeze": True},
        {"reverse": True},
        pytest.param({"steady": SMOOTHED}, marks=needs_vidstab),
    ],
    ids=["plain", "fast", "frozen", "reversed", "smoothed"],
)
def test_a_shot_that_starts_in_a_held_picture_shows_it(folder, final, extra):
    held = BLUE_HELD_FROM_1_TO_4_SECONDS
    orange_blue_green(folder.root / "screen.mp4", held, blue_frames=1)
    video = rendered(folder, final, **{"in": 2, "until": 1}, **extra)
    assert pixel(video, at=0) == near(BLUE)
    assert pixel(video, at=0.4) == near(BLUE)


@pytest.mark.parametrize(
    ("frame_times", "blue_frames", "start", "held"),
    [
        (BLUE_HELD_FROM_1_TO_4_SECONDS, 1, 2.0, True),
        (BLUE_HELD_FROM_1_TO_4_SECONDS, 1, 1.02, True),
        (BLUE_HELD_FROM_1_TO_4_SECONDS, 1, 3.98, True),
        (BLUE_HELD_FROM_1_TO_4_SECONDS, 1, 0.51, False),
        (BLUE_HELD_FROM_1_TO_4_SECONDS, 1, 4.51, False),
        (EVEN, 30, 1.01, False),
    ],
    ids=["middle", "just after it", "near its end", "before", "after", "even clip"],
)
def test_only_a_start_in_a_held_picture_counts(
    tmp_path, frame_times, blue_frames, start, held
):
    orange_blue_green(tmp_path / "clip.mp4", frame_times, blue_frames)
    assert render.starts_in_a_held_picture(tmp_path / "clip.mp4", start) == held


def test_a_file_whose_times_start_late_is_read_as_before(tmp_path):
    clip, late = tmp_path / "clip.mp4", tmp_path / "late.ts"
    orange_blue_green(clip, EVEN, blue_frames=30)
    ffmpeg("-i", clip, "-c", "copy", "-output_ts_offset", "60", late)
    assert not render.starts_in_a_held_picture(late, 1.01)
