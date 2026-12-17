import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from pocketmagpie import render
from pocketmagpie.cli import app
from pocketmagpie.presets import Format, presets
from pocketmagpie.scan import File, Video
from pocketmagpie.state import open_folder

BASE = {"fps": 30, "bitrate_mbps": 10, "max_upscale": 1.5}


def clip(width, height):
    facts = dict.fromkeys(("primaries", "transfer", "matrix"))
    video = Video(
        width=width, height=height, rotation=0, fps=30, nominal_fps=30, start=0,
        duration=5, bit_depth=8, **facts,
    )  # fmt: skip
    return File(id="f", path="a", copies=[], kind="video", clip="c001", video=video)


def size(style, file, part):
    return render.frame_size(Format(**BASE, **style), [(file, part)])


@pytest.mark.parametrize(
    "style, message",
    [
        ({"size": "1351x1080"}, "even numbers"),
        ({"size": "8194x1080"}, "even numbers"),
        ({"size": "10x1080"}, "even numbers"),
        ({"aspect": "1:1"}, "needs size, or aspect and long_edge"),
        ({"long_edge": "source"}, "needs size, or aspect and long_edge"),
        ({"size": "1080 by 1080"}, "pattern"),
        ({"aspect": "1:1", "long_edge": "huge"}, "long_edge"),
        ({"aspect": "1:1", "long_edge": 9000}, "or source"),
        ({"aspect": "1:1", "long_edge": 1080, "mode": "stretch"}, "mode"),
    ],
)
def test_a_wrong_format_says_how_to_fix_it(style, message):
    with pytest.raises(ValidationError, match=message):
        Format(**BASE, **style)


def test_an_exact_size_gives_an_aspect_that_two_digits_cannot():
    style = {"size": "3840x1600"}
    assert size(style, clip(3840, 2160), (0, 0, 1, 1))[:2] == (3840, 1600)
    assert size(style, clip(3840, 2160), (0, 0, 1, 0.5))[2] == 1


def test_source_size_follows_the_clip_without_enlarging_it():
    style = {"aspect": "16:9", "long_edge": "source"}
    assert size(style, clip(3840, 2160), (0, 0, 1, 1)) == (3840, 2160, 1)
    assert size(style, clip(1920, 1080), (0, 0, 1, 1)) == (1920, 1080, 1)
    assert size(style, clip(1920, 1080), (0, 0, 0.5, 0.5))[:2] == (960, 540)
    assert size(style, clip(9000, 6000), (0, 0, 1, 1))[:2] == (8192, 4608)


def test_source_size_of_a_crop_is_only_as_large_as_the_crop():
    style = {"aspect": "9:16", "long_edge": "source"}
    part = (0.3, 0, 1215 / 3840, 1)
    width, height, upscale = size(style, clip(3840, 2160), part)
    assert (width, height) == (1214, 2160)
    assert upscale == pytest.approx(1, abs=0.001)


def test_source_size_of_a_whole_picture_between_bars_stays_in_the_source_edge():
    style = {"aspect": "9:16", "long_edge": "source"}
    width, height, upscale = size(style, clip(3840, 2160), (0, 0, 1, 1))
    assert (width, height) == (2160, 3840)
    assert upscale == pytest.approx(0.5625)


def test_the_smallest_shown_part_decides_the_source_size():
    style = Format(**BASE, aspect="1:1", long_edge="source")
    shown = [
        (clip(3840, 2160), (0, 0, 0.5625, 1)),
        (clip(1280, 720), (0, 0, 0.5625, 1)),
    ]
    assert render.frame_size(style, shown)[:2] == (720, 720)


def test_old_formats_keep_their_fingerprint_and_size(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    formats = presets(folder).formats
    dumped = formats["square"].model_dump()
    assert set(dumped) == {"aspect", "long_edge", "fps", "bitrate_mbps", "max_upscale"}
    assert render.frame_size(formats["square"], [])[:2] == (1080, 1080)
    assert render.frame_size(formats["reels_vertical"], [])[:2] == (1080, 1920)


def test_a_new_format_is_added_with_set_folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    runner = CliRunner()
    made = runner.invoke(
        app,
        [
            "set-folder",
            "presets.formats.wide.size=1350x1080",
            "presets.formats.wide.fps=30",
            "presets.formats.wide.bitrate_mbps=12",
            "presets.formats.wide.max_upscale=1.5",
            "presets.formats.wide.mode=fit",
        ],
    )
    assert made.exit_code == 0, made.stderr
    wide = presets(folder).formats["wide"]
    assert (wide.exact(), wide.mode) == ((1350, 1080), "fit")
    refused = runner.invoke(app, ["set-folder", "presets.formats.wide.size=1351x1080"])
    assert (refused.exit_code, "even numbers" in refused.stderr) == (1, True)
    larger = runner.invoke(app, ["set-folder", "presets.formats.square.size=1080x1350"])
    assert larger.exit_code == 0, larger.stderr
    assert presets(folder).formats["square"].exact() == (1080, 1350)
