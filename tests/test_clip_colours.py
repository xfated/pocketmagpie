import shutil

import pytest
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie import clip_colours
from pocketmagpie.cli import app
from pocketmagpie.clip_colours import ClipColour, ClipColours
from pocketmagpie.proxies import make_proxies
from pocketmagpie.scan import scan
from pocketmagpie.state import open_folder

ORANGE, BLUE, GREEN = "#c86414", "#1e46aa", "#2d8c46"


def two_colour_clip(path, wide, narrow):
    graph = ",".join(
        [
            f"color=c=0x{wide[1:]}:s=320x180:r=30:d=1",
            "format=gbrp",
            f"drawbox=x=iw*2/3:y=0:w=iw/3:h=ih:color=0x{narrow[1:]}:t=fill",
            "scale=out_color_matrix=bt709:out_range=tv",
            "format=yuv420p",
        ]
    )
    tags = ["-color_primaries", "bt709", "-color_trc", "bt709"]
    tags += ["-colorspace", "bt709"]
    ffmpeg("-f", "lavfi", "-i", graph, *tags, "-crf", 8, path)


@pytest.fixture(scope="module")
def coloured(shared_template):
    def build(made):
        two_colour_clip(made / "a.mp4", ORANGE, BLUE)
        two_colour_clip(made / "b.mp4", BLUE, GREEN)
        folder = open_folder(made)
        scan(folder)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)

    return shared_template("clip_colours", build)


@pytest.fixture(autouse=True)
def project(tmp_path, coloured, monkeypatch):
    shutil.copytree(coloured, tmp_path / "coloured")
    monkeypatch.chdir(tmp_path / "coloured")
    open_folder(tmp_path / "coloured")


def assert_near(found, wanted):
    def rgb(colour):
        return bytes.fromhex(colour[1:])

    assert max(abs(a - b) for a, b in zip(rgb(found), rgb(wanted))) <= 6


def test_a_clip_gives_its_colours_with_their_shares_largest_first():
    [clip] = pmag("colours", "c001")["clips"]
    wide, narrow = clip["colours"]
    assert_near(wide["hex"], ORANGE)
    assert_near(narrow["hex"], BLUE)
    assert (wide["share"], narrow["share"]) == pytest.approx((0.67, 0.33), abs=0.03)


def test_the_project_colours_name_the_clips_that_hold_them():
    project = pmag("colours")["project"]
    assert [each["clips"] for each in project] == [["c001", "c002"], ["c001"], ["c002"]]
    for each, wanted in zip(project, (BLUE, ORANGE, GREEN), strict=True):
        assert_near(each["hex"], wanted)


def test_a_strong_colour_of_one_clip_comes_before_the_greys_of_all():
    greys = [ClipColour(hex="#777777", share=0.8), ClipColour(hex="#222222", share=0.1)]
    clips = [
        ClipColours(clip=f"c00{number}", colours=[*greys, *strong])
        for number, strong in enumerate(
            ([ClipColour(hex=ORANGE, share=0.1)], [], []), 1
        )
    ]
    [first, *_] = clip_colours.project_colours(clips)
    assert (first.hex, first.clips) == (ORANGE, ["c001"])


def test_a_colour_joins_the_one_it_is_nearest_to():
    light, dark, nearer_dark = "#999999", "#2e2e2e", "#4f4f4f"
    clips = [
        ClipColours(clip=f"c00{number}", colours=[ClipColour(hex=colour, share=share)])
        for number, (colour, share) in enumerate(
            ((light, 1), (dark, 0.9), (nearer_dark, 0.5)), 1
        )
    ]
    found = [each.clips for each in clip_colours.project_colours(clips)]
    assert sorted(found) == [["c001"], ["c002", "c003"]]


def test_a_second_call_does_not_decode_again(monkeypatch):
    first = pmag("colours")
    monkeypatch.setattr(clip_colours, "first_frame", None)
    assert pmag("colours") == first


def test_an_unknown_clip_is_refused():
    result = CliRunner().invoke(app, ["colours", "c009"])
    assert "c009 isn't a clip" in result.stderr
