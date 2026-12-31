import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from helpers import ffmpeg

from pocketmagpie import black_bars, workflows
from pocketmagpie.black_bars import (
    finished_video,
    save_with_bars,
    shapes_with_bars,
)
from pocketmagpie.machines import cancel_render, last_job
from pocketmagpie.render import render_step, rendered
from pocketmagpie.scan import read_video
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.tools import run_tool

SMALL_SIZES = {
    "reels_vertical": {"long_edge": 320},
    "landscape_1080": {"long_edge": 320},
    "square": {"long_edge": 180},
}
UPRIGHT = ["reels_vertical", "feed_portrait", "portrait_3x4", "portrait_2x3"]
BORDERED = "color=c=gray:s={}:r=30:d={},drawbox=t=8:c=white"


@pytest.fixture
def folder(tmp_path):
    folder = open_folder(tmp_path)
    folder.state.mkdir(parents=True, exist_ok=True)
    FolderSettings(presets={"formats": SMALL_SIZES}).save(folder.state / "folder.json")
    return folder


def made(folder, name, size="320x180", seconds=1.0, place=None):
    path = (place or folder.root / "Exports") / name
    path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(
        *("-f", "lavfi", "-i", BORDERED.format(size, seconds)),
        *("-f", "lavfi", "-i", f"sine=d={seconds}", "-pix_fmt", "yuv420p"),
        *("-c:a", "aac", path),
    )
    return path


def first_frame(path):
    video = read_video(path)
    one = ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray"]
    raw = run_tool("ffmpeg", "-i", path, *one)
    return np.frombuffer(raw, np.uint8).reshape(video.height, video.width).astype(int)


def frame_count(path):
    counted = ["-count_frames", "-show_entries", "stream=nb_read_frames"]
    shown = [*("-select_streams", "v", "-of", "csv=p=0"), *counted]
    return int(run_tool("ffprobe", *shown, path))


def sound_of(path):
    return run_tool("ffmpeg", "-i", path, "-map", "0:a", "-c", "copy", "-f", "md5")


def offered(folder, video):
    return [shape.format for shape in shapes_with_bars(folder, video)]


@pytest.mark.parametrize(
    ("size", "name", "target", "wanted", "black"),
    [
        ("320x180", "landscape_1080", "reels_vertical", (180, 320), "above and below"),
        ("240x160", "landscape_3x2", "landscape_1080", (320, 180), "at the sides"),
    ],
)
def test_the_whole_picture_is_in_the_middle_with_black_around_it(
    folder, size, name, target, wanted, black
):
    video = made(folder, f"trip-{name}-r1-1111aaaa.mp4", size)
    before = video.read_bytes()
    [shape] = [s for s in shapes_with_bars(folder, video) if s.format == target]
    assert (shape.width, shape.height, shape.black, shape.file) == (
        *wanted,
        black,
        None,
    )

    [copy] = save_with_bars(folder, video, [target])

    frame = first_frame(copy)
    assert frame.shape == wanted[::-1]
    turned = frame if black == "above and below" else frame.T
    bright = np.flatnonzero(turned.mean(axis=1) > 40)
    assert turned[: bright[0]].max() < 30 and turned[bright[-1] + 1 :].max() < 30
    assert bright[0] == pytest.approx(len(turned) - 1 - bright[-1], abs=2)
    picture = turned[bright[0] : bright[-1] + 1]
    for edge in (picture[1], picture[-2], picture[:, 1], picture[:, -2]):
        assert edge.mean() > 200
    assert picture[len(picture) // 2, picture.shape[1] // 2] == pytest.approx(
        128, abs=8
    )
    assert frame_count(copy) == frame_count(video)
    assert sound_of(copy) == sound_of(video)
    assert video.read_bytes() == before


def test_only_a_wide_video_has_other_shapes_and_never_21x9(folder):
    wide = made(folder, "trip-landscape_1080-r1-1111aaaa.mp4")
    assert offered(folder, wide) == [
        "landscape_3x2",
        "landscape_4x3",
        "square",
        *UPRIGHT,
    ]
    photo = made(folder, "trip-landscape_3x2-r1-2222aaaa.mp4", "240x160")
    both = ["landscape_4k", "landscape_1080"]
    assert offered(folder, photo) == [*both, "landscape_4x3", "square", *UPRIGHT]
    cinema = made(folder, "trip-cinema_21x9-r1-3333aaaa.mp4", "336x144")
    wider = [*both, "landscape_3x2", "landscape_4x3", "square", *UPRIGHT]
    assert offered(folder, cinema) == wider
    for name, size in [
        ("trip-reels_vertical-r1-4444aaaa.mp4", "180x320"),
        ("trip-square-r1-5555aaaa.mp4", "180x180"),
        ("trip-landscape_1080_with_bars-r1-6666aaaa.mp4", "320x180"),
    ]:
        assert offered(folder, made(folder, name, size)) == []


def test_each_copy_is_made_once_and_counts_as_a_finished_video(folder):
    video = made(folder, "Trip-landscape_1080-r3b-1111aaaa.mp4")
    with pytest.raises(UserError, match="cinema_21x9.*Fix:.*reels_vertical"):
        save_with_bars(folder, video, ["square", "cinema_21x9"])
    assert list((folder.root / "Exports").iterdir()) == [video]

    copies = save_with_bars(folder, video, ["reels_vertical", "square"])

    assert [copy.name.rsplit("-", 1)[0] for copy in copies] == [
        "Trip-reels_vertical_with_bars-r3b",
        "Trip-square_with_bars-r3b",
    ]
    before = [copy.stat().st_mtime_ns for copy in copies]
    assert save_with_bars(folder, video, ["reels_vertical", "square"]) == copies
    assert [copy.stat().st_mtime_ns for copy in copies] == before
    other = made(folder, "Trip-landscape_1080-r3b-2222aaaa.mp4")
    [of_other] = save_with_bars(folder, other, ["square"])
    assert of_other != copies[1]
    shape = next(s for s in shapes_with_bars(folder, video) if s.format == "square")
    assert shape.file == copies[1].name
    listed = rendered(folder, None)[copies[0]]
    assert (listed.format, listed.final) == ("reels_vertical_with_bars", True)
    assert render_step(folder, final=True).stamp() is None
    sizes = SMALL_SIZES | {"square": {"long_edge": 160}}
    FolderSettings(presets={"formats": sizes}).save(folder.state / "folder.json")
    [smaller] = save_with_bars(folder, video, ["square"])
    assert smaller != copies[1] and copies[1].is_file()


def test_another_workflow_has_its_own_copies(folder):
    first = made(folder, "Trip-landscape_1080-r1-1111aaaa.mp4")
    workflows.new_workflow(folder.root, "Grand", copy=False, chat_running=False)
    second = open_folder(folder.root)
    video = made(second, f"Trip--{second.workflow}-landscape_1080-r1-2222aaaa.mp4")

    [copy] = save_with_bars(second, video, ["square"])

    assert copy in rendered(second, None)
    assert copy not in rendered(folder, None)
    with pytest.raises(UserError, match="Fix:"):
        finished_video(second, first.name)


def test_only_a_finished_video_of_this_folder_is_taken(folder, tmp_path):
    name = "trip-landscape_1080-r1-1111aaaa.mp4"
    with pytest.raises(UserError, match="Fix: pmag render --final"):
        finished_video(folder, name)
    video = made(folder, name)
    draft = "trip-landscape_1080-r1-draft-1111aaaa.mp4"
    made(folder, draft, place=folder.output)
    made(folder, "my own.mp4")
    elsewhere = made(folder, name, place=tmp_path / "elsewhere")
    tilde = made(folder, "~trip-landscape_1080-r1-1111aaaa.mp4")
    assert finished_video(folder, tilde.name) == tilde
    tilde.unlink()
    assert finished_video(folder, name) == video
    assert finished_video(folder, str(video)) == video
    assert finished_video(folder, f"Exports/{name}") == video
    for refused in (draft, "my own.mp4", str(elsewhere)):
        with pytest.raises(UserError, match=f"Fix: name one of: {name}"):
            finished_video(folder, refused)


def test_the_command_lists_saves_and_says_why_not(folder, pmag):
    wide = made(folder, "trip-landscape_1080-r1-1111aaaa.mp4")
    upright = made(folder, "trip-reels_vertical-r1-2222aaaa.mp4", "180x320")
    listed = json.loads(pmag("black-bars", wide.name, "--json").stdout)["shapes"]
    assert [shape["format"] for shape in listed] == offered(folder, wide)
    assert "180x320, black above and below" in pmag("black-bars", wide.name).stdout

    both = ["--formats", "square,reels_vertical", "--json"]
    saved = json.loads(pmag("black-bars", wide.name, *both).stdout)["files"]

    assert [path.split("_with_bars")[0].rsplit("-", 1)[1] for path in saved] == [
        "square",
        "reels_vertical",
    ]
    saved_by = last_job(render_step(folder, final=True)).id
    for video, why in [
        (upright.name, "isn't wider than high"),
        (saved[0], "already has black bars"),
    ]:
        for formats in ([], ["--formats", "square"]):
            refused = pmag("black-bars", video, *formats)
            assert refused.exit_code != 0 and why in refused.stderr
    for formats in ("", ","):
        refused = pmag("black-bars", wide.name, "--formats", formats)
        assert refused.exit_code != 0 and "choose from" in refused.stderr
    assert last_job(render_step(folder, final=True)).id == saved_by


def test_a_stopped_copy_leaves_nothing_behind(folder, monkeypatch):
    video = made(folder, "trip-landscape_1080-r1-1111aaaa.mp4", seconds=20)
    exports = video.parent

    def in_real_time(name, *args, **options):
        slow = ["-re", *args] if name == "ffmpeg" else args
        return run_tool(name, *slow, **options)

    monkeypatch.setattr(black_bars, "run_tool", in_real_time)
    with ThreadPoolExecutor() as pool:
        running = pool.submit(save_with_bars, folder, video, ["square"])
        deadline = time.monotonic() + 20
        while not list(exports.glob(".partial-*")):
            assert time.monotonic() < deadline and not running.done()
            threading.Event().wait(0.05)
        assert cancel_render(folder.artifacts / "stamps").cancelled
        with pytest.raises(UserError, match="cancelled"):
            running.result(20)
    assert list(exports.iterdir()) == [video]
    assert last_job(render_step(folder, final=True)).state == "cancelled"
