import json

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from pocketmagpie import render
from pocketmagpie.assemble import ProjectSettings, Revision
from pocketmagpie.cli import app
from pocketmagpie.presets import Format, presets
from pocketmagpie.scan import File, Video
from pocketmagpie.state import config_path, open_folder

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
        ({"size": "1351x1080"}, "even numbers from 16 to 8192"),
        ({"size": "8194x1080"}, "even numbers from 16 to 8192"),
        ({"size": "10x1080"}, "even numbers from 16 to 8192"),
        ({"aspect": "1:1"}, "needs size, or aspect and long_edge"),
        ({"long_edge": "source"}, "needs size, or aspect and long_edge"),
        ({"size": "1080 by 1080"}, "such as 1080x1350"),
        ({"aspect": "1:1", "long_edge": "huge"}, "Fix: write a number"),
        ({"aspect": "1:1", "long_edge": 9000}, "Fix: write a number"),
        ({"aspect": "1:1", "long_edge": 1350.5}, "Fix: write a number"),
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


def test_source_size_of_a_picture_shorter_than_the_format_keeps_its_short_side():
    style = {"aspect": "16:9", "long_edge": "source"}
    assert size(style, clip(1440, 1080), (0, 0, 1, 1)) == (1920, 1080, 1)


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


NEWER_FORMATS = {
    "portrait_3x4": (1080, 1440),
    "portrait_2x3": (1080, 1620),
    "landscape_3x2": (1620, 1080),
    "landscape_4x3": (1440, 1080),
    "cinema_21x9": (2520, 1080),
}
# Written down from main at 5a1bb75, before the formats above were added. Every saved draft
# holds this value, so a change to it marks them all as out of date.
PRESETS_OF_DRAFTS_SAVED_BEFORE = "b2:91302245bd5e0b39cfa00c1d1a36ed0d"


def presets_fingerprint(folder, **settings):
    cut = Revision(
        alternative="a",
        revision=1,
        parent=None,
        command="assemble",
        settings=ProjectSettings(**settings),
        clips=[],
    )
    return render.render_inputs(folder, cut)["presets"]


@pytest.mark.parametrize("name, frame", NEWER_FORMATS.items())
def test_a_newer_format_has_its_size(tmp_path, name, frame):
    (tmp_path / "Trip").mkdir()
    style = presets(open_folder(tmp_path / "Trip")).formats[name]
    assert render.frame_size(style, [])[:2] == frame


def test_a_newer_format_counts_only_in_a_video_that_uses_it(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    assert presets_fingerprint(folder) == PRESETS_OF_DRAFTS_SAVED_BEFORE
    used = presets_fingerprint(folder, formats=["landscape_3x2"])
    assert used != PRESETS_OF_DRAFTS_SAVED_BEFORE
    change = ["set-folder", "presets.formats.cinema_21x9.bitrate_mbps=21"]
    assert CliRunner().invoke(app, change).exit_code == 0
    assert presets_fingerprint(folder) == PRESETS_OF_DRAFTS_SAVED_BEFORE
    assert presets_fingerprint(folder, formats=["landscape_3x2"]) == used


def test_a_newer_format_counts_as_the_default_of_a_folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    change = ["set-folder", "presets.defaults.formats=landscape_3x2"]
    assert CliRunner().invoke(app, change).exit_code == 0
    before = presets_fingerprint(folder)
    change = ["set-folder", "presets.formats.landscape_3x2.bitrate_mbps=15"]
    assert CliRunner().invoke(app, change).exit_code == 0
    assert presets_fingerprint(folder) != before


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


def test_long_edge_accepts_whole_numbers_in_any_form():
    for edge in (1350, 1350.0, "1350"):
        assert Format(**BASE, aspect="4:5", long_edge=edge).long_edge == 1350


def test_a_format_with_size_ignores_aspect_and_long_edge_in_the_folder(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    runner = CliRunner()
    changes = ["presets.formats.square.size=1080x1350"]
    assert runner.invoke(app, ["set-folder", *changes]).exit_code == 0
    longer = runner.invoke(app, ["set-folder", "presets.formats.square.long_edge=900"])
    assert longer.exit_code == 0, longer.stderr
    square = presets(folder).formats["square"]
    assert render.frame_size(square, [])[:2] == (1080, 1350)


def test_a_size_in_config_and_a_long_edge_in_the_folder_do_not_crash(tmp_path):
    (tmp_path / "Trip").mkdir()
    folder = open_folder(tmp_path / "Trip")
    runner = CliRunner()
    saved = json.loads(config_path().read_text())
    saved["presets"] = {"formats": {"square": {"size": "1080x1350"}}}
    config_path().write_text(json.dumps(saved))
    changed = runner.invoke(app, ["set-folder", "presets.formats.square.long_edge=900"])
    assert changed.exit_code == 0, changed.stderr
    assert presets(folder).formats["square"].exact() == (1080, 1350)


def test_a_wrong_size_from_set_folder_has_one_fix(tmp_path):
    (tmp_path / "Trip").mkdir()
    open_folder(tmp_path / "Trip")
    refused = CliRunner().invoke(
        app, ["set-folder", "presets.formats.square.size=1351x1080"]
    )
    assert refused.exit_code == 1
    assert refused.stderr.count("Fix:") == 1
