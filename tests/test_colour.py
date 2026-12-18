import subprocess
from itertools import product
from pathlib import Path

import numpy as np
import pytest
from typer.testing import CliRunner

from pocketmagpie import colour
from pocketmagpie.cli import app
from pocketmagpie.colour import (
    LUMA,
    Grade,
    Tone,
    curves,
    grade,
    match,
    measure_tone,
    middle,
)
from pocketmagpie.project import parse_settings
from pocketmagpie.scan import File, Video
from pocketmagpie.state import FolderSettings, UserError, open_folder
from pocketmagpie.tools import find_tool


def ramp(red=0, blue=0):
    grey = np.linspace(40, 200, 10_000)
    return np.stack([grey + red, grey, grey + blue], axis=1)[None].astype(np.uint8)


def test_a_tone_is_the_light_and_the_tint_of_the_grey_parts():
    tone = measure_tone(ramp(red=10, blue=-15))
    assert tone.light == pytest.approx(120 / 255, abs=0.01)
    assert tone.black == pytest.approx(42 / 255, abs=0.01)
    assert tone.white == pytest.approx(199 / 255, abs=0.01)
    assert (tone.red, tone.blue) == pytest.approx((10 / 255, -15 / 255), abs=0.003)
    sea = np.full((1, 20_000, 3), (20, 90, 160), np.uint8)
    assert measure_tone(np.hstack([ramp(red=10), sea])).blue == 0
    assert measure_tone(sea).blue is None
    assert middle([tone, measure_tone(sea)]).blue == tone.blue
    assert middle([]) is None


def test_matching_goes_part_of_the_way_and_never_far():
    def after(goal, strength=1.0):
        mine = Tone(light=0.4, black=0, white=1, red=0, blue=0)
        gamma = match(mine, Tone(black=0, white=1, **goal), strength)
        grey = "color=c=0x666666:s=64x64,format=gbrpf32le"
        source = ["-f", "lavfi", "-i", f"{grey},{curves(gamma)}format=rgb24"]
        command = [find_tool("ffmpeg"), "-v", "error", *source, "-frames:v", "1"]
        raw = subprocess.run(
            [*command, "-f", "rawvideo", "-"], check=True, capture_output=True
        ).stdout
        return np.frombuffer(raw, np.uint8).reshape(-1, 3).mean(axis=0) / 255

    near = pytest.approx
    assert after({"light": 0.46}) == near([0.46] * 3, abs=0.01)
    assert after({"light": 0.46}, 0.5) == near([0.43] * 3, abs=0.01)
    assert after({"light": 0.9}) == near([0.48] * 3, abs=0.01)
    assert after({"light": 0.1}) == near([0.32] * 3, abs=0.01)
    tinted = after({"light": 0.4, "red": 0.02, "blue": -0.3})
    assert tinted == near([0.42, 0.4, 0.37], abs=0.01)

    grey = Tone(light=0.4, black=0, white=1)
    assert match(grey, Tone(light=0.4, black=0, white=1, red=0.1), 1) is None
    assert match(grey, Tone(light=0.5, black=0, white=1), 0) is None
    dark, bright = Tone(light=0, black=0, white=0), Tone(light=1, black=1, white=1)
    assert match(dark, bright, 1)[0] < 1 < match(bright, dark, 1)[0]
    levels = np.linspace(0, 1, 1001)
    for light, goal in ((0.1, 0.02), (0.1, 0.3), (0.9, 0.99)):
        for grey in (0.129, 0.85, 1):
            mine = Tone(light=light, black=0, white=1, grey=grey, red=0.11, blue=0)
            wanted = Tone(light=goal, black=0, white=1, grey=0.5, red=0, blue=0)
            red, green, _ = match(mine, wanted, 1)
            apart = levels**green - levels**red
            # The curves are stored to three places, which adds a hair.
            assert apart.min() >= 0 and 0.005 < apart.max() <= 0.0302


def test_warnings_say_how_to_correct_a_clip(tmp_path):
    folder = open_folder(tmp_path)
    facts = {"width": 64, "height": 64, "rotation": 0, "fps": 30, "nominal_fps": 30}
    facts |= {"start": 0, "duration": 1, "bit_depth": 10, "primaries": "x"}
    about = {"copies": [], "kind": "video", "camera": "dji"}

    def found(profile, transfer, black=0.0, ids=("c1",)):
        settings = FolderSettings(colour_profiles={"dji": profile})
        settings.save(folder.state / "folder.json")
        video = Video(**facts, matrix="x", transfer=transfer)
        files = [File(id=id, path=id, clip=id, **about, video=video) for id in ids]
        tone = Tone(light=0.4, black=black, white=0.6)
        return " ".join(colour.warnings(folder, files, {id: [tone] for id in ids}))

    unknown = found("auto", "log", black=0.1, ids=("c1", "c2"))
    assert unknown.startswith(
        "c1, c2: the file doesn't say how its colour was recorded"
    )
    assert "c1, c2: there is so little contrast" in unknown
    assert "pmag set-folder colour_profiles.dji=<profile>" in unknown
    for profile, transfer, problem in (
        ("auto", "bt709", ""),
        ("auto", "smpte2084", ""),
        ("normal", "arib-std-b67", "set to normal"),
        ("dlog", "arib-std-b67", "set to dlog"),
        ("normal", "log", ""),
        ("hdr", "bt709", "set to hdr"),
        ("hdr", "smpte2084", ""),
        ("hdr", "log", ""),
    ):
        warning = found(profile, transfer)
        assert problem in warning
        assert bool(warning) == bool(problem)
    assert "may be log" in found("normal", "bt709", black=0.1)
    assert found("dlog2", "bt709", black=0.1) == ""
    assert found("mine", "bt709", black=0.1) == ""
    assert "an own conversion (pmag luts)" in unknown
    assert found("normal", "bt709", black=0.04) == ""


def test_a_lut_that_cant_be_used_is_refused_and_nothing_is_copied(
    tmp_path, cube, monkeypatch
):
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)

    def add(path, *options):
        return CliRunner().invoke(app, ["luts", "add", str(path), *options])

    other = tmp_path / "other.cube"
    other.write_text("TITLE x\nLUT_1D_SIZE 4\n0 0 0\n1 1 1\n")
    broken = tmp_path / "broken.cube"
    broken.write_text("LUT_3D_SIZE 2\n0 0 0\n")
    big = tmp_path / "big.cube"
    with big.open("wb") as file:
        file.truncate(50 * 1024 * 1024 + 1)
    empty = tmp_path / "empty.cube"
    empty.write_text("hello\n")
    (tmp_path / "d.cube").mkdir()
    notes = tmp_path / "notes.txt"
    notes.write_text("LUT_3D_SIZE 2\n")
    for path, options, error in (
        (notes, (), "not a .cube file"),
        (other, (), "is a 1D LUT; PocketMagpie needs a 3D one"),
        (broken, (), "ffmpeg can't use"),
        (empty, (), "has no LUT_3D_SIZE line"),
        (big, (), "too large"),
        (tmp_path / "d.cube", (), "not a file"),
        (tmp_path / "missing.cube", (), "not a file"),
        (cube(), ("--name=Two Words",), "name"),
        (cube(), ("--name=dlog",), "already used"),
        (cube(), ("--name=muted_film",), "already used"),
    ):
        result = add(path, "--kind=look", *options)
        assert result.exit_code == 1 and error in result.stderr
    assert not (Path.home() / ".pocketmagpie/luts").exists()

    with big.open("r+b") as file:
        file.truncate(50 * 1024 * 1024)
    assert "too large" not in add(big, "--kind=look").stderr
    good = tmp_path / "with title.cube"
    good.write_text('TITLE "Café"\n' + cube().read_text(), encoding="utf-8")
    assert add(good, "--kind=conversion").exit_code == 0
    again = add(cube("with_title.cube", green=1), "--kind=look")
    assert "already used" in again.stderr
    stored = Path.home() / ".pocketmagpie/luts/conversions/with_title.cube"
    assert stored.read_bytes() == good.read_bytes()
    assert not list(here.iterdir())
    assert not (Path.home() / ".pocketmagpie/luts/looks").exists()


def test_a_look_must_exist_when_it_is_set(cube):
    CliRunner().invoke(
        app, ["luts", "add", str(cube("conv.cube")), "--kind=conversion"]
    )
    CliRunner().invoke(app, ["luts", "add", str(cube("mine.cube")), "--kind=look"])
    for name in ("nothing", "conv", "../looks/mine"):
        with pytest.raises(UserError, match="no look called .*mine.*pmag luts add"):
            colour.look_path(name)
    assert colour.look_path("mine").name == "mine.cube"
    assert parse_settings({"look": {"preset": "gone"}}).look.preset == "gone"
    with pytest.raises(UserError, match="look.preset"):
        parse_settings({"look": {"preset": "../mine"}})


def test_a_missing_conversion_says_how_to_add_it(tmp_path, cube):
    folder = open_folder(tmp_path)
    FolderSettings(colour_profiles={"cam": "mine"}).save(folder.state / "folder.json")
    video = Video(
        width=64,
        height=64,
        rotation=0,
        fps=30,
        nominal_fps=30,
        start=0,
        duration=1,
        bit_depth=10,
        primaries="x",
        matrix="x",
        transfer="x",
    )
    file = File(
        id="c", path="c", clip="c1", copies=[], kind="video", camera="cam", video=video
    )
    with pytest.raises(UserError, match="own conversion mine .*pmag luts add"):
        colour.check_lut(folder, file)
    CliRunner().invoke(app, ["luts", "add", str(cube("mine.cube")), "--kind=look"])
    with pytest.raises(UserError, match="mine is a look, not a conversion"):
        colour.check_lut(folder, file)
    CliRunner().invoke(
        app, ["luts", "add", str(cube("m.cube")), "--name=mine2", "--kind=conversion"]
    )
    FolderSettings(colour_profiles={"cam": "mine2"}).save(folder.state / "folder.json")
    colour.check_lut(folder, file)
    assert "lut3d=" in colour.to_rgb(folder, file)
    for profile in ("auto", "normal", "hdr"):
        FolderSettings(colour_profiles={"cam": profile}).save(
            folder.state / "folder.json"
        )
        colour.check_lut(folder, file)
        assert "lut3d" not in colour.to_rgb(folder, file)
    FolderSettings.model_construct(colour_profiles={"cam": "../looks/mine"}).save(
        folder.state / "folder.json"
    )
    assert colour._conversion("../looks/mine") is None
    FolderSettings(colour_profiles={"cam": "dlog2"}).save(folder.state / "folder.json")
    with pytest.raises(UserError, match="dlog2_to_rec709.cube is missing.*fetch_luts"):
        colour.check_lut(folder, file)


def test_each_grade_control_moves_the_picture_its_way():
    def after(*rgb, **controls):
        return grade(np.array([rgb]), Grade(**controls))[0]

    grey = np.linspace(0, 1, 101)[:, None] * np.ones(3)
    assert grade(grey, Grade()) == pytest.approx(grey, abs=1e-6)
    assert after(0.5, 0.5, 0.5, exposure=1)[0] > 0.6
    assert after(0.5, 0.5, 0.5, exposure=-1)[0] < 0.4
    assert after(0.7, 0.7, 0.7, contrast=0.5)[0] > 0.7
    assert after(0.2, 0.2, 0.2, contrast=0.5)[0] < 0.2
    assert after(0.7, 0.7, 0.7, contrast=-0.5)[0] < 0.7
    assert after(0.2, 0.2, 0.2, shadows=1)[0] > 0.25
    assert after(0.8, 0.8, 0.8, highlights=1)[0] > 0.85
    assert after(0.5, 0.5, 0.5, shadows=1, highlights=-1)[0] == pytest.approx(
        0.5, abs=0.1
    )
    warm = after(0.5, 0.5, 0.5, warmth=1)
    assert warm[0] > warm[1] > warm[2]
    magenta = after(0.5, 0.5, 0.5, tint=1)
    assert magenta[1] < min(magenta[0], magenta[2])
    assert after(1, 1, 1, warmth=1, tint=1) == pytest.approx([1, 1, 1], abs=0.01)
    assert np.ptp(after(0.8, 0.4, 0.2, saturation=-1)) < 1e-6
    assert np.ptp(after(0.6, 0.5, 0.4, saturation=1)) > 0.2


def test_brightness_never_turns_back_with_every_control_at_its_extremes():
    grey = np.linspace(0, 1, 101)[:, None] * np.ones(3)
    names = ("exposure", "contrast", "highlights", "shadows", "warmth", "tint")
    for extremes in product((-1, 1), repeat=len(names) + 1):
        *others, saturation = extremes
        controls = dict(zip(names, others, strict=True), saturation=saturation)
        controls["exposure"] *= 2
        graded = grade(grey, Grade(**controls))
        assert np.diff(graded @ LUMA).min() > -1e-9


PICTURE_POINTS = np.array(
    [
        [0.1, 0.1, 0.1],
        [0.5, 0.5, 0.5],
        [0.9, 0.9, 0.9],
        [0.95, 0.97, 1.0],
        [0.8, 0.4, 0.2],
        [0.2, 0.5, 0.7],
    ]
)
GRADED_AS_FIRST_WRITTEN = [
    (
        {"exposure": 1.2},
        [
            [0.145, 0.145, 0.145],
            [0.652, 0.652, 0.652],
            [0.952, 0.952, 0.952],
            [0.977, 0.987, 1.0],
            [0.895, 0.543, 0.287],
            [0.287, 0.652, 0.827],
        ],
    ),
    (
        {"exposure": -1.5},
        [
            [0.062, 0.062, 0.062],
            [0.334, 0.334, 0.334],
            [0.778, 0.778, 0.778],
            [0.876, 0.922, 1.0],
            [0.627, 0.26, 0.126],
            [0.126, 0.334, 0.511],
        ],
    ),
    (
        {"contrast": 0.6},
        [
            [0.046, 0.046, 0.046],
            [0.524, 0.524, 0.524],
            [0.958, 0.958, 0.958],
            [0.985, 0.993, 1.0],
            [0.881, 0.376, 0.132],
            [0.132, 0.524, 0.781],
        ],
    ),
    (
        {"contrast": -0.6},
        [
            [0.205, 0.205, 0.205],
            [0.485, 0.485, 0.485],
            [0.765, 0.765, 0.765],
            [0.8, 0.814, 0.835],
            [0.695, 0.415, 0.275],
            [0.275, 0.485, 0.625],
        ],
    ),
    (
        {"highlights": 0.7},
        [
            [0.101, 0.101, 0.101],
            [0.541, 0.541, 0.541],
            [0.948, 0.948, 0.948],
            [0.978, 0.988, 1.0],
            [0.868, 0.425, 0.204],
            [0.204, 0.541, 0.768],
        ],
    ),
    (
        {"shadows": -0.7},
        [
            [0.052, 0.052, 0.052],
            [0.459, 0.459, 0.459],
            [0.899, 0.899, 0.899],
            [0.95, 0.97, 1.0],
            [0.796, 0.343, 0.132],
            [0.132, 0.459, 0.687],
        ],
    ),
    (
        {"warmth": 0.8},
        [
            [0.109, 0.098, 0.089],
            [0.544, 0.492, 0.444],
            [0.979, 0.885, 0.8],
            [0.992, 0.962, 0.946],
            [0.87, 0.393, 0.178],
            [0.217, 0.492, 0.622],
        ],
    ),
    (
        {"tint": -0.8},
        [
            [0.095, 0.102, 0.095],
            [0.473, 0.51, 0.473],
            [0.852, 0.918, 0.852],
            [0.925, 0.98, 0.974],
            [0.757, 0.408, 0.189],
            [0.189, 0.51, 0.662],
        ],
    ),
    (
        {"saturation": 0.5},
        [
            [0.1, 0.1, 0.1],
            [0.5, 0.5, 0.5],
            [0.9, 0.9, 0.9],
            [0.941, 0.971, 1.0],
            [0.965, 0.365, 0.065],
            [0.075, 0.525, 0.825],
        ],
    ),
    (
        {
            "exposure": 0.7,
            "contrast": 0.4,
            "highlights": 0.3,
            "shadows": 0.5,
            "warmth": -0.4,
            "tint": 0.3,
            "saturation": -0.3,
        },
        [
            [0.111, 0.113, 0.121],
            [0.656, 0.666, 0.699],
            [0.97, 0.975, 0.99],
            [0.99, 0.995, 0.998],
            [0.823, 0.556, 0.374],
            [0.352, 0.644, 0.811],
        ],
    ),
]


def test_the_grade_maths_gives_the_same_colours_as_when_it_was_first_written():
    for controls, wanted in GRADED_AS_FIRST_WRITTEN:
        got = grade(PICTURE_POINTS, Grade(**controls))
        assert got == pytest.approx(np.array(wanted), abs=0.0015), controls


def test_a_neutral_grade_is_the_one_with_every_control_at_0():
    assert Grade().is_neutral
    assert not Grade(tint=0.1).is_neutral


def test_colours_outside_the_range_are_graded_as_the_nearest_inside_it():
    wild = np.array([[-0.5, 1.5, 2.0], [0.3, -1.0, 0.9]])
    for controls, _ in GRADED_AS_FIRST_WRITTEN:
        by = Grade(**controls)
        assert grade(wild, by) == pytest.approx(grade(np.clip(wild, 0, 1), by))
