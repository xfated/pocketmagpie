import shutil

import cv2
import numpy as np
import pytest
from helpers import ffmpeg, pmag
from typer.testing import CliRunner

from pocketmagpie.cli import app
from pocketmagpie.colour_choices import (
    choices_to_offer,
    colours_carried,
    measure_colours,
    pictures_of_choices,
    tint,
    tinted_picture,
)
from pocketmagpie.pipeline import set_settings
from pocketmagpie.proxies import make_proxies, proxy_path, still, thumbnail_moment
from pocketmagpie.scan import library, scan
from pocketmagpie.state import Brief, ColourChoice, UserError, open_folder

ORANGE = (230, 120, 20)
BLUE = (40, 100, 200)
PALE = (225, 220, 215)
GREY = (90, 90, 90)
SKIN = (200, 150, 125)
EVERY = [
    ColourChoice.warm_and_cool,
    ColourChoice.soft_and_pale,
    ColourChoice.one_bright_colour,
]
MIXED = [(ORANGE, 2), (BLUE, 2), (PALE, 16)]


def picture(*parts):
    pixels = [rgb for rgb, count in parts for _ in range(count)]
    return np.array([pixels], np.uint8)


def measured(*pictures):
    return [measure_colours(picture(*parts)) for parts in pictures]


def offered(*pictures, saved=ColourChoice.claude_picks):
    found = measured(*pictures)
    return choices_to_offer(colours_carried(found), len(found), saved)


def carried(*pictures):
    return colours_carried(measured(*pictures)).choices


def test_which_choices_the_pictures_carry():
    assert offered(MIXED, MIXED, MIXED) == EVERY
    hardly_cool = [(ORANGE, 10), (BLUE, 1), (PALE, 10)]
    assert ColourChoice.warm_and_cool not in carried(*[hardly_cool] * 3)
    light, dark = [(PALE, 20)], [(GREY, 20)]
    assert ColourChoice.soft_and_pale in carried(light, light, dark)
    assert ColourChoice.soft_and_pale not in carried(light, dark, dark)
    spot, everywhere = [(ORANGE, 2), (GREY, 18)], [(ORANGE, 15), (GREY, 5)]
    assert ColourChoice.one_bright_colour in carried(spot, spot, spot)
    assert ColourChoice.one_bright_colour not in carried(*[everywhere] * 3)
    haze = [(ORANGE, 2), ((170, 140, 100), 18)]
    assert ColourChoice.one_bright_colour not in carried(haze, haze, haze)


def test_choices_are_offered_only_when_worth_asking_and_a_saved_one_stays():
    assert offered(*[[(GREY, 20)]] * 3) == []
    assert offered() == []
    assert offered(MIXED) == []
    assert offered(MIXED, MIXED) == []
    light = [[(PALE, 20)]] * 3
    assert offered(*light) == []
    assert offered(*light, saved=ColourChoice.warm_and_cool) == EVERY[:2]
    assert offered(saved=ColourChoice.warm_and_cool) == EVERY[:1]


def test_every_choice_starts_with_the_clip_that_shows_all_of_them_best():
    found = measured(
        [(GREY, 20)],
        [(ORANGE, 5), (GREY, 15)],
        [(PALE, 20)],
        [(ORANGE, 4), (BLUE, 8), (PALE, 8)],
        [(ORANGE, 2), (GREY, 18)],
    )
    shown = pictures_of_choices(EVERY, found, 30)
    assert [first for first, *_ in shown] == [3, 3, 3]
    assert pictures_of_choices([ColourChoice.soft_and_pale], found, 30)[0][0] == 2


def test_only_the_first_picture_is_in_two_choices_while_there_are_other_clips():
    nine = pictures_of_choices(EVERY, measured(*[MIXED] * 9), 30)
    assert len({at for row in nine for at in row}) == 7
    four = pictures_of_choices(EVERY, measured(*[MIXED] * 4), 30)
    assert [len(set(row)) for row in four] == [3, 3, 3]


def test_one_bright_colour_prefers_a_small_bright_part_among_grey():
    haze = [(ORANGE, 2), ((170, 140, 100), 18)]
    spot = [(ORANGE, 2), (GREY, 18)]
    beside_blue = [(ORANGE, 2), (BLUE, 8), (GREY, 10)]
    found = measured(haze, spot, haze, spot, beside_blue)
    choice = [ColourChoice.one_bright_colour]
    assert pictures_of_choices(choice, found, 30) == [[4, 1, 3]]


def tinted(choice, rgb, bright_hue=30):
    return tint(choice, picture((rgb, 1)), bright_hue)[0, 0].astype(int).tolist()


def chroma(rgb):
    return max(rgb) - min(rgb)


def test_each_tint_does_what_its_name_says_and_skin_stays_skin():
    red, _, blue = tinted(ColourChoice.warm_and_cool, ORANGE)
    assert red - blue >= ORANGE[0] - ORANGE[2]
    red, _, blue = tinted(ColourChoice.warm_and_cool, BLUE)
    assert red < BLUE[0] and blue >= BLUE[2]

    soft = tinted(ColourChoice.soft_and_pale, BLUE)
    assert min(soft) >= min(BLUE) + 30
    assert chroma(BLUE) * 0.7 <= chroma(soft) < chroma(BLUE)

    assert chroma(tinted(ColourChoice.one_bright_colour, ORANGE)) >= chroma(ORANGE)
    assert chroma(tinted(ColourChoice.one_bright_colour, BLUE)) < chroma(BLUE) / 2

    for choice in EVERY:
        red, green, blue = tinted(choice, SKIN)
        assert red > green > blue, choice
        assert abs(red - blue - (SKIN[0] - SKIN[2])) <= 30, choice
    red, green, blue = tinted(ColourChoice.warm_and_cool, (45, 31, 27))
    assert red > green > blue
    poppy = (220, 20, 50)
    assert chroma(tinted(ColourChoice.one_bright_colour, poppy, 0)) >= chroma(poppy)
    beside_blue = tinted(ColourChoice.one_bright_colour, SKIN, 210)
    assert chroma(beside_blue) >= chroma(SKIN) * 0.6


def mixed_clip(path):
    boxes = [(0, "0xe67814"), (64, "0x2864c8")]
    drawn = "".join(f"drawbox=x={x}:y=0:w=64:h=ih:color={c}:t=fill," for x, c in boxes)
    graph = (
        f"color=c=0xe1dcd7:s=320x180:r=30:d=1,format=gbrp,{drawn}"
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    )
    tags = ["-color_primaries", "bt709", "-color_trc", "bt709"]
    tags += ["-colorspace", "bt709"]
    ffmpeg("-f", "lavfi", "-i", graph, *tags, "-crf", 8, path)


@pytest.fixture(scope="module")
def mixed(shared_template):
    def build(made):
        mixed_clip(made / "a.mp4")
        for name in ["b.mp4", "c.mp4", "d.mp4"]:
            shutil.copy(made / "a.mp4", made / name)
            with (made / name).open("ab") as copy:
                copy.write(name.encode())
        folder = open_folder(made)
        scan(folder)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            make_proxies(folder)

    return shared_template("colour_choices", build)


@pytest.fixture
def folder(tmp_path, mixed, monkeypatch):
    shutil.copytree(mixed, tmp_path / "mixed")
    monkeypatch.chdir(tmp_path / "mixed")
    return open_folder(tmp_path / "mixed")


def test_the_command_offers_choices_on_the_clips_that_are_not_left_out(folder):
    rows = pmag("colours", "--choices")["choices"]
    assert [row["choice"] for row in rows] == EVERY
    assert [len(row["clips"]) for row in rows] == [3, 3, 3]
    assert {row["hue"] for row in rows} == {30}
    file = library(folder).files[0]
    shown = tinted_picture(folder, file, ColourChoice.warm_and_cool, 30)
    blue, _, red = cv2.imdecode(np.frombuffer(shown, np.uint8), 1)[108, 10]
    assert blue > red

    set_settings(folder, {"exclude_clips": ["c001"]}, "set")
    proxy_path(folder, library(folder).files[1]).unlink()
    assert pmag("colours", "--choices")["choices"] == []

    Brief(colours=ColourChoice.soft_and_pale).save(folder.artifacts / "brief.json")
    rows = pmag("colours", "--choices")["choices"]
    assert "soft_and_pale" in [row["choice"] for row in rows]
    assert {clip for row in rows for clip in row["clips"]} == {"c003", "c004"}

    refused = CliRunner().invoke(app, ["colours", "c003", "--choices"])
    assert refused.exit_code != 0
    assert "--choices" in refused.stderr


def test_a_clip_whose_still_is_a_link_is_neither_followed_nor_measured(
    folder, tmp_path
):
    file = library(folder).files[0]
    path = still(folder, file, thumbnail_moment(file))
    outside = tmp_path / "outside.jpg"
    path.rename(outside)
    path.symlink_to(outside)
    with pytest.raises(UserError, match="is a link"):
        tinted_picture(folder, file, ColourChoice.warm_and_cool, 30)
    rows = pmag("colours", "--choices")["choices"]
    assert {clip for row in rows for clip in row["clips"]} == {"c002", "c003", "c004"}
