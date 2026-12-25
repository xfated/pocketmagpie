import json

import numpy as np
import pytest
from helpers import CLICKS, ffmpeg, pmag

from pocketmagpie import analyse, colour, render
from pocketmagpie.assemble import Clip, Head, Revision
from pocketmagpie.project import ProjectSettings
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import library, scan
from pocketmagpie.state import open_folder
from pocketmagpie.tools import run_tool

ORANGE, BLUE = (180, 90, 40), (40, 120, 200)


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    return open_folder(tmp_path / "Trip")


def gif(path, rate, *colours, seconds=1):
    sources = []
    for red, green, blue in colours:
        picture = f"color=c=0x{red:02x}{green:02x}{blue:02x}:s=320x180:r={rate}"
        sources += ["-f", "lavfi", "-i", f"{picture}:d={seconds}"]
    exact = f"concat=n={len(colours)},split[a][b];[a]palettegen[p];[b][p]paletteuse"
    ffmpeg(*sources, "-filter_complex", exact, path)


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


def cut_one_shot(folder, start, end):
    [file] = library(folder).files
    clip = Clip(slot=1, shot="s1", file=file.id, **{"in": start}, out=end, why="")
    head = Head(alternative="a", revision=1)
    edits = folder.artifacts / "edits"
    Revision(
        **head.model_dump(),
        parent=None,
        command="assemble",
        settings=ProjectSettings.model_validate({"look": {"preset": None}}),
        clips=[clip],
    ).save(edits / "a/r0001.json")
    head.save(edits / "head.json")


@pytest.mark.hardware
@pytest.mark.parametrize("final", [False, True], ids=["draft", "final"])
def test_a_gif_shot_keeps_its_colours(folder, monkeypatch, final):
    monkeypatch.setattr("pocketmagpie.presets.HARDWARE", False)
    gif(folder.root / "two.gif", 10, ORANGE, BLUE)
    scan(folder)
    make_proxies(folder)
    cut_one_shot(folder, 1.2, 1.7)
    monkeypatch.setattr(
        "pocketmagpie.song.find_beats", lambda samples: ([0.5, 1, 1.5], [0.5])
    )
    pmag("song", CLICKS)
    [path] = render.render(folder, final=final).files
    raw = run_tool("ffmpeg", "-i", path, "-pix_fmt", "rgb24", "-f", "rawvideo")
    probe = [
        "-select_streams",
        "V",
        "-show_entries",
        "stream=width,height",
        "-of",
        "json",
    ]
    [size] = json.loads(run_tool("ffprobe", *probe, path))["streams"]
    frames = np.frombuffer(raw, np.uint8).reshape(-1, size["height"], size["width"], 3)
    middle = frames[2, size["height"] // 2 - 8 : size["height"] // 2 + 8]
    assert middle.mean(axis=(0, 1)) == pytest.approx(BLUE, abs=4)
