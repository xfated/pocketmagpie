import json
import re

import pytest
from helpers import ffmpeg, pmag, song_and_lengths
from test_steady import needs_vidstab

from pocketmagpie import analyse, colour, render, steady
from pocketmagpie.proxies import make_proxies, proxy_size, ready_proxy, thumbnail
from pocketmagpie.scan import library, scan
from pocketmagpie.state import open_folder
from pocketmagpie.tools import run_tool

ORANGE, BLUE = (180, 90, 40), (40, 120, 200)
GREEN, PURPLE, OLIVE = (60, 160, 70), (140, 60, 160), (150, 150, 50)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def gif(path, rate, *colours, seconds=1, last_shown=None):
    sources = []
    for red, green, blue in colours:
        picture = f"color=c=0x{red:02x}{green:02x}{blue:02x}:s=320x180:r={rate}"
        sources += ["-f", "lavfi", "-i", f"{picture}:d={seconds}"]
    exact = f"concat=n={len(colours)},split[a][b];[a]palettegen[p];[b][p]paletteuse"
    held = ["-final_delay", last_shown * 100] if last_shown else []
    ffmpeg(*sources, "-filter_complex", exact, *held, path)


def slow_gif(path):
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x180:r=0.5:d=10", path)


def test_a_gif_gets_a_usable_frame_rate_and_no_colour_warning(folder):
    slow_gif(folder.root / "slow.gif")
    gif(folder.root / "still.gif", 1, ORANGE)
    gif(folder.root / "fast.gif", 100, BLUE, seconds=0.5)
    result = scan(folder)
    assert (result.videos, result.slow_motion) == (3, 0)
    found = {file.path: file for file in library(folder).files}
    rates = {
        name: (file.video.fps, file.video.nominal_fps) for name, file in found.items()
    }
    assert rates["slow.gif"] == (10, 10)
    assert rates["still.gif"] == (10, 60)
    assert rates["fast.gif"] == (60, 60)
    assert colour.warnings(folder, found.values(), {}) == []


def test_a_slow_gif_is_analysed(folder):
    slow_gif(folder.root / "slow.gif")
    scan(folder)
    make_proxies(folder)
    shot, *_ = analyse.analyse(folder).shots
    assert len(analyse.load_scores_of_each_second(folder).by_file[shot.file]) == 10


def held_gif(path):
    """Five pictures, shown for 0.1, 3, 0.1, 0.1 and 0.1 s."""
    sources = []
    for red, green, blue in (ORANGE, BLUE, GREEN, PURPLE, OLIVE):
        picture = f"color=c=0x{red:02x}{green:02x}{blue:02x}:s=320x180:r=10:d=0.1"
        sources += ["-f", "lavfi", "-i", picture]
    held = "concat=n=5,settb=1/10,setpts='if(lt(N,2),N,N+29)'"
    exact = "split[a][b];[a]palettegen[p];[b][p]paletteuse"
    ffmpeg(*sources, "-filter_complex", f"{held},{exact}", "-fps_mode", "vfr", path)


def gif_without_delays(path, colour_of_it):
    gif(path, 10, colour_of_it, seconds=0.1)
    delay_block = re.compile(rb"\x21\xf9\x04.{4}\x00", re.DOTALL)
    path.write_bytes(delay_block.sub(b"", path.read_bytes()))


def pixel(path, at=0.2):
    one = "format=rgb24,crop=16:16,scale=1:1"
    shown = ["-ss", str(at), "-i", path, "-frames:v", "1", "-vf", one]
    return list(run_tool("ffmpeg", *shown, "-pix_fmt", "rgb24", "-f", "rawvideo"))


def rendered(folder, final, **shot):
    song_and_lengths(folder)
    pmag("build", json.dumps({"clips": [{"clip": "c001", **shot}]}))
    [path] = render.render(folder, final=final).files
    return path


def near(colour_wanted):
    return pytest.approx(list(colour_wanted), abs=5)


@pytest.fixture
def beats(monkeypatch):
    monkeypatch.setattr("pocketmagpie.song.find_beats", lambda samples: ([1], [1]))


def scanned_with_proxies(folder):
    scan(folder)
    make_proxies(folder)
    [file] = library(folder).files
    return file


@pytest.mark.parametrize("final", [False, True], ids=["draft", "final"])
def test_a_cut_in_a_held_picture_shows_that_picture(folder, beats, final):
    held_gif(folder.root / "held.gif")
    scanned_with_proxies(folder)
    assert pixel(rendered(folder, final, **{"in": 0.5, "until": 1})) == near(BLUE)


@needs_vidstab
@pytest.mark.parametrize("final", [False, True], ids=["draft", "final"])
def test_a_gif_can_be_smoothed(folder, beats, final):
    held_gif(folder.root / "held.gif")
    scanned_with_proxies(folder)
    steady = {"smoothing": 0.5, "edges": "zoom"}
    video = rendered(folder, final, **{"in": 0.5, "until": 1, "steady": steady})
    assert pixel(video) == near(BLUE)


@needs_vidstab
def test_smoothing_a_large_gif_searches_as_its_small_copy_needs(
    folder, beats, monkeypatch
):
    source = "color=s=2000x1128:r=10:d=2"
    ffmpeg("-f", "lavfi", "-i", source, folder.root / "big.gif")
    scanned_with_proxies(folder)
    searched, choose = [], steady.search_options
    monkeypatch.setattr(
        steady,
        "search_options",
        lambda long_edge: searched.append(long_edge) or choose(long_edge),
    )
    smoothing = {"smoothing": 0.5, "edges": "zoom"}
    rendered(folder, False, **{"in": 0.5, "until": 1, "steady": smoothing})
    assert set(searched) == {2000}


def test_a_gif_without_delays_can_be_frozen(folder, beats):
    gif_without_delays(folder.root / "still.gif", BLUE)
    file = scanned_with_proxies(folder)
    assert (file.video.duration, file.video.fps) == (0.1, 10)
    video = rendered(folder, True, **{"in": 0, "until": 1, "freeze": True})
    assert pixel(video, at=0.8) == near(BLUE)


def test_a_gif_without_a_picture_is_refused(folder):
    header_only = b"GIF89a\x40\x01\xb4\x00\x00\x00\x00;"
    (folder.root / "empty.gif").write_bytes(header_only)
    assert list(scan(folder).unreadable) == ["empty.gif"]


def test_the_profile_of_unknown_cameras_leaves_a_gif_alone(folder):
    gif(folder.root / "blue.gif", 10, BLUE)
    scan(folder)
    pmag("set-folder", "colour_profiles.unknown=hdr")
    assert make_proxies(folder).warnings == []
    [file] = library(folder).files
    assert pixel(ready_proxy(folder, file)) == near(BLUE)


def test_the_small_copy_of_a_large_gif_is_as_large_as_a_photos(folder):
    ffmpeg("-f", "lavfi", "-i", "color=s=1600x900:r=10:d=0.2", folder.root / "big.gif")
    file = scanned_with_proxies(folder)
    assert proxy_size(folder, file) == (1600, 900)


def test_a_gif_whose_last_picture_covers_the_middle_has_a_thumbnail(folder):
    gif(folder.root / "ends.gif", 10, ORANGE, BLUE, seconds=0.1, last_shown=3)
    file = scanned_with_proxies(folder)
    assert thumbnail(folder, file).exists()
