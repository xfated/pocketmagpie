import json
import re
import shutil
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest
from helpers import (
    build_two_shots,
    cut,
    ffmpeg,
    make_trip,
    pmag,
    prepare_two_shots,
    rotated_jpeg,
)
from typer.testing import CliRunner

from pocketmagpie import effects, render
from pocketmagpie.cli import app
from pocketmagpie.library import hash_of
from pocketmagpie.pictures import pictures
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_step
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import find_tool, run_tool

DRAFT_LONG_EDGE = 640
WIDTH, HEIGHT = 360, 640
CENTRE = (HEIGHT // 2, WIDTH // 2)
FROM, TO = 7 / 30, 0.8


@pytest.fixture(scope="module")
def trip(shared_template):
    def build(made):
        make_trip(made, 640)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr("pocketmagpie.presets.HARDWARE", False)
            folder = open_folder(made)
            make_proxies(folder)
            prepare_two_shots(made)

    return shared_template("overlay", build)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def folder(tmp_path, home, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
    pmag("set-folder", f"presets.draft.long_edge={DRAFT_LONG_EDGE}")
    cut(folder, {"look": {"preset": None}})
    return folder


def solid(path, colour="red", size="16x16", frames=1):
    ffmpeg(
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color={colour}:s={size}:r=10",
        "-frames:v",
        frames,
        path,
    )
    return path


def add(*args):
    return CliRunner().invoke(app, ["pictures", "add", *map(str, args), "--json"])


def overlay(**settings):
    return {
        "effect": "overlay",
        "from": FROM,
        "to": TO,
        "settings": {"picture": "logo", **settings},
    }


def frames(kind="draft"):
    [video] = pmag("render", f"--{kind}")["files"]
    raw = run_tool("ffmpeg", "-i", Path(video), "-pix_fmt", "rgb24", "-f", "rawvideo")
    height, width = (HEIGHT, WIDTH) if kind == "draft" else (540, 304)
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(int)


def build(folder, monkeypatch, *uses):
    build_two_shots(folder, monkeypatch)
    pmag("build", json.dumps({"effects": list(uses)}))


def test_a_picture_is_added_only_when_it_is_one_still_picture(home, tmp_path):
    text = tmp_path / "words.png"
    text.write_text("not a picture")
    assert "can't be read as one still picture" in add(text).stderr
    video = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=d=0.2", video)
    assert "not a picture file" in add(video).stderr
    assert "is not a file" in add(tmp_path).stderr
    assert "is not a file" in add("/dev/null").stderr
    moving = tmp_path / "moving.png"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=16x16:r=10:d=1", "-f", "apng", moving)
    assert "animated PNG" in add(moving).stderr
    wide = solid(tmp_path / "wide.png", size="8194x2")
    assert "too large" in add(wide).stderr
    good = solid(tmp_path / "My Logo.png", size="32x16")
    assert "not allowed" in add(good, "--name", "Bad Name").stderr

    made = json.loads(add(good).stdout)
    assert made["name"] == "my_logo"
    assert (home / ".pocketmagpie/pictures/my_logo.png").exists()
    other = solid(tmp_path / "other.png")
    assert "already used" in add(other, "--name", "my_logo").stderr
    assert add(other, "--name", "some-thing").exit_code == 0
    shown = json.loads(CliRunner().invoke(app, ["pictures", "--json"]).stdout)
    assert [
        (row["name"], row["width"], row["height"]) for row in shown["pictures"]
    ] == [
        ("my_logo", 32, 16),
        ("some-thing", 16, 16),
    ]
    assert CliRunner().invoke(app, ["pictures", "list"]).stdout.startswith("my_logo")


def test_a_hand_placed_bad_picture_is_refused_with_a_fix(home):
    folder = home / ".pocketmagpie/pictures"
    folder.mkdir(parents=True)
    (folder / "bad.png").write_text("not a picture")
    with pytest.raises(UserError, match="Fix: use a PNG"):
        pictures.check("bad")


def test_a_linked_pocketmagpie_folder_is_refused_with_a_fix(home, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    home.mkdir()
    (home / ".pocketmagpie").symlink_to(elsewhere)
    result = add(solid(tmp_path / "red.png"), "--name", "logo")
    assert result.exit_code != 0
    assert "Fix: remove the link" in result.stderr


def test_an_unknown_picture_is_refused_with_a_fix(folder, home, monkeypatch):
    build_two_shots(folder, monkeypatch)
    result = CliRunner().invoke(
        app, ["build", json.dumps({"effects": [overlay()]}), "--json"]
    )
    assert result.exit_code != 0
    assert "no picture called logo" in result.stderr
    assert "pmag pictures list" in result.stderr


def test_the_filter_places_a_picture_by_fractions_of_the_video(home, tmp_path):
    add(solid(tmp_path / "logo.png", size="32x16"), "--name", "logo")
    canvas = effects.Canvas(1000, 500, 25, 1, 2, tmp_path / "cache", 0, 100, "effect")
    text = effects.find("overlay").make(
        canvas, "logo", 0.85, 0.1, 0.2, 0.5, 0.25, 0.5, 0
    )
    assert "scale=200:-1" in text
    assert "x='main_w*0.850000-overlay_w/2':y='main_h*0.100000-overlay_h/2'" in text
    assert "colorchannelmixer=aa=0.500000" in text
    assert "fade=t=in:st=1.000000:d=0.250000:alpha=1" in text
    assert "fade=t=out:st=1.460000:d=0.500000:alpha=1" in text
    assert "rotate" not in text
    [copy] = (tmp_path / "cache").iterdir()
    assert copy.suffix == ".png"
    assert (
        effects.find("overlay").make(canvas, "logo", rotation=30).count("rotate=") == 1
    )


def test_a_picture_is_over_the_video_only_at_the_effects_time(
    folder, monkeypatch, tmp_path
):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay(x=0.25, y=0.75, width=0.5))
    shown = frames()
    inside = (int(HEIGHT * 0.75), int(WIDTH * 0.25))
    outside = (int(HEIGHT * 0.75), int(WIDTH * 0.25) + WIDTH * 11 // 36)
    for n in (8, 15, 23):
        assert shown[n][inside][0] > 200 and shown[n][inside][1:].max() < 60
        assert shown[n][outside][1] > 30
    for n in (0, 6, 24, 30):
        assert shown[n][inside][1] > 30 or shown[n][inside][0] < 200
    square = shown[15][:, :, 0] > 200
    rows, columns = np.where(square)
    assert (rows.max() - rows.min() + 1, columns.max() - columns.min() + 1) == (
        pytest.approx(WIDTH / 2, abs=3),
        pytest.approx(WIDTH / 2, abs=3),
    )


def test_an_effect_half_a_frame_before_a_cut_is_on_the_last_frame_before_it(
    folder, monkeypatch, tmp_path
):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay(width=1))
    load = render.load_revision

    def tied(folder):
        cut = load(folder)
        [use] = cut.effects
        moved = use.model_copy(update={"from_": 14.5 / 30})
        return cut.model_copy(update={"effects": [moved]})

    monkeypatch.setattr(render, "load_revision", tied)
    shown = frames()
    red = [shown[n][CENTRE][0] > 200 and shown[n][CENTRE][1] < 60 for n in (13, 14, 15)]
    assert red == [False, True, True]


def test_a_picture_keeps_its_own_shape(folder, monkeypatch, tmp_path):
    solid(tmp_path / "bar.png", size="40x10")
    add(tmp_path / "bar.png", "--name", "logo")
    build(folder, monkeypatch, overlay(width=0.5))
    rows, columns = np.where(frames()[15][:, :, 0] > 200)
    assert (rows.max() - rows.min() + 1, columns.max() - columns.min() + 1) == (
        pytest.approx(WIDTH / 8, abs=3),
        pytest.approx(WIDTH / 2, abs=3),
    )


def test_opacity_blends_and_fades_ramp(folder, monkeypatch, tmp_path):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay(opacity=0.5))
    half = frames()[15][CENTRE]
    assert 100 < half[0] < 200 and 20 < half[1] < 100
    pmag("build", json.dumps({"effects": [overlay(fade_in=0.3, fade_out=0.3)]}))
    reds = frames()[:, CENTRE[0], CENTRE[1], 0]
    assert reds[8] < reds[12] < reds[16]
    assert reds[16] > 200 > reds[22] > reds[24]


def test_two_pictures_can_be_over_one_shot(folder, monkeypatch, tmp_path):
    solid(tmp_path / "red.png")
    solid(tmp_path / "green.png", colour="lime")
    add(tmp_path / "red.png", "--name", "logo")
    add(tmp_path / "green.png", "--name", "other")
    second = overlay(x=0.8, y=0.2, width=0.1) | {
        "settings": {"picture": "other", "x": 0.8, "y": 0.2, "width": 0.1}
    }
    build(folder, monkeypatch, overlay(x=0.2, y=0.8, width=0.1), second)
    shown = frames()[15]
    assert shown[int(HEIGHT * 0.8), int(WIDTH * 0.2)][0] > 200
    assert shown[int(HEIGHT * 0.2), int(WIDTH * 0.8)][1] > 200


def test_a_changed_picture_makes_the_shots_again(folder, home, monkeypatch, tmp_path):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay())
    before = render_step(folder, final=False).inputs()
    assert before["pictures/logo"].startswith("b2:")
    assert frames()[15][CENTRE][0] > 200
    solid(home / ".pocketmagpie/pictures/logo.png", colour="blue")
    after = render_step(folder, final=False).inputs()
    assert after["pictures/logo"] != before["pictures/logo"]
    shown = frames()[15][CENTRE]
    assert shown[2] > 200 and shown[0] < 60


def test_a_removed_picture_is_an_error_when_rendering(
    folder, home, monkeypatch, tmp_path
):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay())
    (home / ".pocketmagpie/pictures/logo.png").unlink()
    assert render_step(folder, final=False).inputs()["pictures/logo"] == "missing"
    with pytest.raises(UserError, match="no picture called logo"):
        effects.filters(
            effects.Use.model_validate(overlay() | {"settings": {"picture": "logo"}}),
            effects.Canvas(720, 1280, 30, 0, 1, tmp_path, 0, 30, "effect"),
        )


def test_a_final_has_the_picture_where_the_draft_has_it(folder, monkeypatch, tmp_path):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay(x=0.25, y=0.75, width=0.5))
    final = frames("final")
    spot = (int(540 * 0.75), int(304 * 0.25))
    assert final[15][spot][0] > 200 and final[15][spot][1] < 60
    assert final[3][spot][1] > 30 and final[27][spot][1] > 30


def test_a_picture_can_be_turned(folder, monkeypatch, tmp_path):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    build(folder, monkeypatch, overlay(width=0.25, rotation=45))
    rows, columns = np.where(frames()[15][:, :, 0] > 200)
    assert columns.max() - columns.min() + 1 == pytest.approx(
        WIDTH * 0.25 * 2**0.5, abs=5
    )
    assert rows.max() - rows.min() + 1 == pytest.approx(WIDTH * 0.25 * 2**0.5, abs=5)


def turned_keys(*values):
    return [{"at": at, "value": value} for at, value in values]


def bright_box(frame):
    rows, columns = np.where(frame[:, :, 0] > 200)
    return rows.min(), rows.max(), columns.min(), columns.max()


def test_a_keyed_rotation_turns_the_picture_over_the_effects_time(
    folder, monkeypatch, tmp_path
):
    solid(tmp_path / "bar.png", size="10x40")
    add(tmp_path / "bar.png", "--name", "logo")
    keys = turned_keys((FROM, 0), (0.3, 0), (0.5, 90), (TO, 90))
    build(folder, monkeypatch, overlay(width=0.25, rotation=keys))
    shown = frames()
    top, bottom, left, right = bright_box(shown[8])
    assert bottom - top > 3 * (right - left)
    top, bottom, left, right = bright_box(shown[22])
    assert right - left > 3 * (bottom - top)


def test_a_picture_keeps_its_centre_while_a_keyed_rotation_turns_it(
    folder, monkeypatch, tmp_path
):
    solid(tmp_path / "bar.png", size="10x40")
    add(tmp_path / "bar.png", "--name", "logo")
    keys = turned_keys((FROM, 0), (TO, 180))
    build(folder, monkeypatch, overlay(x=0.25, y=0.75, width=0.1, rotation=keys))
    shown = frames()
    for n in (9, 15, 21):
        top, bottom, left, right = bright_box(shown[n])
        assert (top + bottom) / 2 == pytest.approx(HEIGHT * 0.75, abs=4)
        assert (left + right) / 2 == pytest.approx(WIDTH * 0.25, abs=4)


@pytest.mark.parametrize("rotation", [45, turned_keys((FROM, 45), (TO, 45))])
def test_a_rotation_turns_clockwise(folder, monkeypatch, tmp_path, rotation):
    solid(tmp_path / "bar.png", size="10x40")
    add(tmp_path / "bar.png", "--name", "logo")
    build(folder, monkeypatch, overlay(width=0.25, rotation=rotation))
    rows, columns = np.where(frames()[15][:, :, 0] > 200)
    top_end = columns[rows < rows.min() + 4].mean()
    bottom_end = columns[rows > rows.max() - 4].mean()
    assert top_end > bottom_end


def test_a_rotation_key_outside_the_effects_time_is_refused(
    folder, monkeypatch, tmp_path
):
    solid(tmp_path / "bar.png", size="10x40")
    add(tmp_path / "bar.png", "--name", "logo")
    build_two_shots(folder, monkeypatch)
    keys = turned_keys((FROM, 0), (TO + 1, 90))
    result = CliRunner().invoke(
        app, ["build", json.dumps({"effects": [overlay(rotation=keys)]}), "--json"]
    )
    assert result.exit_code != 0
    assert "rotation" in result.stderr and "outside" in result.stderr


SPANS = [
    (0.05, 0.33),
    (0.45, 0.95),
    (0.2, 0.2 + 1 / 60),
    (0.0, 0.5),
    (0.31, 1.07),
    (0.5 / 24, 1.5 / 24),
]
SHOTS = [(0, 11), (11, 13), (24, 9)]


def span_frames(fps, start, end, before, count, text, source):
    graph = f"format=gbrp,setpts=PTS+{before},{text},setpts=PTS-STARTPTS"
    raw = subprocess.run(
        [
            find_tool("ffmpeg"),
            *("-v", "error", "-f", "lavfi", "-i", f"{source}:s=32x32:r={fps}:d=5"),
            *("-vf", graph, "-frames:v", str(count)),
            *("-pix_fmt", "gray", "-f", "rawvideo", "-"),
        ],
        capture_output=True,
        check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(count, 32, 32)[:, 16, 16]


def frames_enabled_by(fps, before, count, fade_text):
    [expression] = re.findall(r"enable='([^']+)'", fade_text)
    graph = f"setpts=PTS+{before},select='{expression}',showinfo"
    shown = subprocess.run(
        [
            find_tool("ffmpeg"),
            *("-v", "info", "-f", "lavfi", "-i", f"color=white:s=32x32:r={fps}:d=5"),
            *("-vf", graph, "-f", "null", "-"),
        ],
        capture_output=True,
        check=True,
    ).stderr.decode()
    times = re.findall(r"pts_time:\s*([0-9.]+)", shown)
    selected = {round(float(time) * fps) for time in times}
    return selected & set(range(before, before + count))


@pytest.mark.parametrize("fps", [24, 25, 30, 29.97, 60])
@pytest.mark.parametrize(("start", "end"), SPANS)
def test_an_overlay_is_over_the_frames_that_a_fade_covers(
    home, tmp_path, fps, start, end
):
    add(solid(tmp_path / "white.png", colour="white"), "--name", "logo")
    reel = set()
    for before, count in SHOTS:
        on = effects.Canvas(
            32, 32, fps, start, end, tmp_path / "cache", before, count, "effect"
        )
        over = effects.find("overlay").make(on, "logo", 0.5, 0.5, 1)
        picture = span_frames(fps, start, end, before, count, over, "color=black")
        shown = {before + i for i, value in enumerate(picture) if value > 128}
        fade = effects.find("fade").make(on, "in")
        covered = frames_enabled_by(fps, before, count, fade)
        assert shown == covered, (before, count)
        reel |= shown
    assert reel == set(effects.covered_frames(on)) & set(range(33))


def test_a_picture_is_clear_on_its_first_and_last_frame_when_it_fades(home, tmp_path):
    add(solid(tmp_path / "white.png", colour="white"), "--name", "logo")
    on = effects.Canvas(32, 32, 30, 0.2, 1.0, tmp_path / "cache", 0, 40, "effect")
    text = effects.find("overlay").make(on, "logo", 0.5, 0.5, 1, 1, 0.2, 0.2)
    values = span_frames(30, 0.2, 1.0, 0, 40, text, "color=black")
    shown = [i for i, value in enumerate(values) if value > 0]
    assert shown == list(range(7, 29))
    assert values[6] == 0 and values[29] == 0
    assert values[14] == 255


def test_a_picture_is_stored_as_our_own_png_the_right_way_up(home, tmp_path):
    rotated_jpeg(tmp_path / "photo.jpg")
    made = json.loads(add(tmp_path / "photo.jpg").stdout)
    stored = home / ".pocketmagpie/pictures/photo.png"
    assert made["file"].endswith("photo.png") and stored.exists()
    assert stored.read_bytes().startswith(b"\x89PNG")
    shown = json.loads(CliRunner().invoke(app, ["pictures", "--json"]).stdout)
    assert [(row["width"], row["height"]) for row in shown["pictures"]] == [(16, 32)]


def test_a_jpeg_made_by_ffmpeg_is_accepted(home, tmp_path):
    ffmpeg(
        "-f", "lavfi", "-i", "testsrc2=s=640x480", "-frames:v", "1", tmp_path / "a.jpg"
    )
    assert json.loads(add(tmp_path / "a.jpg").stdout)["file"].endswith("a.png")


def test_only_picture_files_are_in_the_library_and_names_keep_dashes(home, tmp_path):
    add(solid(tmp_path / "my-logo.png"))
    folder = home / ".pocketmagpie/pictures"
    (folder / ".DS_Store").write_text("x")
    (folder / "my-logo.txt").write_text("not a picture")
    (folder / "notes.txt").write_text("x")
    shown = json.loads(CliRunner().invoke(app, ["pictures", "--json"]).stdout)
    assert [row["name"] for row in shown["pictures"]] == ["my-logo"]


def test_the_copy_in_the_cache_is_named_by_its_own_bytes(home, tmp_path):
    add(solid(tmp_path / "logo.png"))
    canvas = effects.Canvas(100, 100, 25, 0, 1, tmp_path / "cache", 0, 25, "effect")
    effects.find("overlay").make(canvas, "logo")
    [copy] = (tmp_path / "cache").iterdir()
    stored = home / ".pocketmagpie/pictures/logo.png"
    assert copy.read_bytes() == stored.read_bytes()
    assert copy.stem == hash_of(stored).removeprefix("b2:")


def test_a_keyed_place_moves_the_picture(folder, monkeypatch, tmp_path):
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    slide = [{"at": 8 / 30, "value": 0.2}, {"at": 22 / 30, "value": 0.8}]
    build(folder, monkeypatch, overlay(x=slide, width=0.2))
    shown = frames()

    def centre(n):
        _, columns = np.where(shown[n][:, :, 0] > 200)
        return columns.mean() / WIDTH

    assert centre(8) == pytest.approx(0.2, abs=0.02)
    assert centre(22) == pytest.approx(0.8, abs=0.02)
    assert centre(15) == pytest.approx(0.5, abs=0.02)


def test_a_key_outside_the_effect_is_refused(folder, monkeypatch, tmp_path):
    build_two_shots(folder, monkeypatch)
    solid(tmp_path / "red.png")
    add(tmp_path / "red.png", "--name", "logo")
    outside = overlay(x=[{"at": 0, "value": 0.2}, {"at": 0.5, "value": 0.8}])
    refused = CliRunner().invoke(app, ["build", json.dumps({"effects": [outside]})])
    assert "effect 1: overlay: x: key 1 (at 0) is outside the effect's time" in (
        refused.stderr
    )


CARD_WIDTH, CARD_HEIGHT = 360, 640
ROUNDING = 5


def over(tmp_path, background="black", frames=1, **settings):
    on = effects.Canvas(
        CARD_WIDTH, CARD_HEIGHT, 30, 0, frames / 30, tmp_path / "cache", 0, frames, "o"
    )
    tool = effects.find("overlay")
    checked = tool.settings.model_validate({"picture": "logo", **settings})
    # From yuv, ffmpeg 8 on x86 blackens the last columns of a 360 wide gbrp picture.
    graph = f"format=rgb24,format=gbrp,{tool.make(on, **dict(checked))}"
    source = f"color={background}:s={CARD_WIDTH}x{CARD_HEIGHT}:r=30:d={frames / 30}"
    command = [find_tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", source]
    command += ["-vf", graph, "-frames:v", str(frames), "-pix_fmt", "rgb24"]
    raw = subprocess.run(
        [*command, "-f", "rawvideo", "-"], capture_output=True, check=True
    ).stdout
    shape = (frames, CARD_HEIGHT, CARD_WIDTH, 3)
    return np.frombuffer(raw, np.uint8).reshape(shape).astype(int)


@pytest.fixture
def red_card(home, tmp_path):
    add(solid(tmp_path / "card.png", size="200x100"), "--name", "logo")
    return tmp_path


def turn_x(degrees):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def turn_y(degrees):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def turn_z(degrees):
    c, s = np.cos(np.radians(degrees)), np.sin(np.radians(degrees))
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def expected_corners(
    x=0.5, y=0.5, width=0.5, tilt_x=0, tilt_y=0, rotation=0, perspective=1.5
):
    half = np.array([width * CARD_WIDTH / 2, width * CARD_WIDTH / 4, 0])
    centre = np.array([x * CARD_WIDTH, y * CARD_HEIGHT])
    middle = np.array([CARD_WIDTH / 2, CARD_HEIGHT / 2])
    distance = perspective * CARD_HEIGHT
    turn = turn_z(rotation) @ turn_x(tilt_x) @ turn_y(tilt_y)
    corners = []
    for sign in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        point = turn @ (half * (*sign, 0))
        on_card = centre - middle + point[:2]
        corners.append(middle + on_card * distance / (distance - point[2]))
    return np.array(corners)


def covered(frame):
    return (frame[:, :, 0] > 127) & (frame[:, :, 1] < 128)


def box_of_points(corners):
    return [*corners.min(axis=0), *corners.max(axis=0)]


def box_of_pixels(mask):
    rows, columns = np.where(mask)
    return [columns.min(), rows.min(), columns.max() + 1, rows.max() + 1]


POSES = [
    {"tilt_y": 40},
    {"tilt_x": -55, "perspective": 0.5},
    {"tilt_x": 25, "tilt_y": -35, "rotation": 30, "x": 0.3, "y": 0.2},
    {"tilt_y": 150, "x": 0.7},
    {"tilt_x": 180, "rotation": 15},
]


@pytest.mark.parametrize("pose", POSES)
def test_the_corners_of_a_tilted_picture_land_where_the_maths_says(red_card, pose):
    [frame] = over(red_card, width=0.5, **pose)
    corners = expected_corners(**pose)
    mask = covered(frame)
    assert box_of_pixels(mask) == pytest.approx(box_of_points(corners), abs=1)
    drawn = np.zeros(mask.shape, np.uint8)
    cv2.fillConvexPoly(drawn, np.round(corners * 16).astype(int), 1, shift=4)
    edge = cv2.dilate(drawn, np.ones((3, 3))) - cv2.erode(drawn, np.ones((3, 3)))
    assert not ((mask != drawn.astype(bool)) & ~edge.astype(bool)).any()


def test_a_keyed_width_and_place_keep_the_corners_where_the_maths_says(red_card):
    frames = over(
        red_card,
        frames=16,
        tilt_y=35,
        width=turned_keys((0, 0.3), (0.5, 0.6)),
        x=turned_keys((0, 0.3), (0.5, 0.7)),
    )
    for n, share in ((0, 0), (15, 1)):
        corners = expected_corners(
            tilt_y=35, width=0.3 + 0.3 * share, x=0.3 + 0.4 * share
        )
        assert box_of_pixels(covered(frames[n])) == pytest.approx(
            box_of_points(corners), abs=2
        )


@pytest.mark.parametrize(
    ("background", "low", "high"),
    [("white", (255, 0, 0), (255, 255, 255)), ("black", (0, 0, 0), (255, 0, 0))],
)
def test_a_tilted_picture_has_no_fringe(red_card, background, low, high):
    [frame] = over(red_card, background, tilt_x=15, tilt_y=30, rotation=10)
    assert (frame >= np.array(low) - ROUNDING).all() and (
        frame <= np.array(high) + ROUNDING
    ).all()
    if background == "white":
        assert np.abs(frame[:, :, 1] - frame[:, :, 2]).max() <= 3


@pytest.mark.parametrize(
    "width", [0.5, [{"at": 0, "value": 0.5}, {"at": 1, "value": 1}]]
)
def test_a_tilted_logo_on_clear_black_has_no_dark_rim(home, tmp_path, width):
    logo = tmp_path / "logo.png"
    pixels = np.zeros((400, 800, 4), np.uint8)
    pixels[100:300, 200:600] = (0, 0, 255, 255)
    cv2.imwrite(str(logo), pixels)
    add(logo, "--name", "logo")
    [frame] = over(tmp_path, "white", width=width, tilt_y=30, rotation=10)
    assert frame[:, :, 0].min() >= 252


def test_keys_move_and_turn_a_picture_that_leaves_nothing_behind(red_card):
    x, rotation = turned_keys((0, 0.3), (0.5, 0.7)), turned_keys((0, 0), (0.5, 180))
    frames = over(red_card, frames=16, width=0.3, y=0.7, x=x, rotation=rotation)
    for n in (0, 5, 8, 15):
        corners = expected_corners(
            width=0.3, y=0.7, x=0.3 + 0.4 * n / 15, rotation=12 * n
        )
        drawn = np.zeros(frames[n].shape[:2], np.uint8)
        cv2.fillConvexPoly(drawn, np.round(corners * 16).astype(int), 1, shift=4)
        around, inside = (
            change(drawn, np.ones((5, 5))) > 0 for change in (cv2.dilate, cv2.erode)
        )
        red = covered(frames[n])
        assert red[inside].all() and not red[~around].any(), n


def test_many_keys_make_a_short_filter_however_they_ease(red_card):
    swaying = [
        {"at": n / 30, "value": 20 if n % 2 else -20, "ease": "cubic-in-out"}
        for n in range(30)
    ]
    on = effects.Canvas(360, 640, 30, 0, 1, red_card / "cache", 0, 30, "o")
    tool = effects.find("overlay")
    settings = dict(
        tool.settings.model_validate(
            {"picture": "logo", "tilt_x": swaying, "tilt_y": swaying}
        )
    )
    assert len(tool.make(on, **settings)) < 20_000


def test_a_keyed_tilt_turns_the_picture_smoothly(red_card):
    frames = over(red_card, frames=31, width=0.6, tilt_y=turned_keys((0, 0), (1, 60)))
    widths = [np.ptp(np.where(covered(frame))[1]) for frame in frames]
    steps = -np.diff(widths)
    assert widths[0] - widths[-1] > 70
    assert steps.min() >= -1 and steps.max() <= 8


def test_a_keyed_constant_tilt_is_the_plain_tilt(red_card):
    [plain] = over(red_card, tilt_y=30, tilt_x=10, rotation=5)
    keyed = over(
        red_card,
        frames=2,
        tilt_y=turned_keys((0, 30), (1 / 30, 30)),
        tilt_x=turned_keys((0, 10), (1 / 30, 10)),
        rotation=turned_keys((0, 5), (1 / 30, 5)),
    )
    assert np.abs(keyed - plain).max() <= 3


def test_a_picture_tilted_past_the_edge_shows_mirrored(home, tmp_path):
    halves = tmp_path / "halves.png"
    ffmpeg(
        *("-f", "lavfi", "-i", "color=red:s=100x100"),
        *("-f", "lavfi", "-i", "color=lime:s=100x100"),
        *("-filter_complex", "hstack", "-frames:v", 1, halves),
    )
    add(halves, "--name", "logo")
    [front] = over(tmp_path, width=0.5)
    [back] = over(tmp_path, width=0.5, tilt_y=180)
    left, right = (320, 150), (320, 210)
    assert front[left][0] > 200 and front[right][1] > 200
    assert back[left][1] > 200 and back[right][0] > 200


@pytest.mark.parametrize("pose", [{"tilt_y": 90}, {"tilt_x": 90}, {"tilt_x": -270}])
def test_a_picture_seen_edge_on_is_nothing(red_card, pose):
    [frame] = over(red_card, **pose)
    assert not covered(frame).any()


def test_a_picture_edge_on_off_the_middle_is_a_thin_card(red_card):
    [frame] = over(red_card, width=0.4, x=0.15, tilt_y=90)
    left, _, right, _ = box_of_pixels(covered(frame))
    assert 0 < right - left < 30


def test_a_tilt_that_reaches_the_viewer_is_refused(red_card):
    with pytest.raises(UserError, match="Fix: a larger perspective"):
        over(red_card, width=1, tilt_y=90, perspective=0.3)


def test_a_picture_with_no_tilt_is_drawn_as_before(red_card):
    on = effects.Canvas(360, 640, 30, 0, 1, red_card / "cache", 0, 30, "o")
    make = effects.find("overlay").make
    plain = make(on, "logo", 0.5, 0.5, 0.5, 1, 0, 0, 20)
    assert make(on, "logo", 0.5, 0.5, 0.5, 1, 0, 0, 20, 0, 0, 3) == plain
    assert "perspective" not in plain and "premultiply" not in plain
