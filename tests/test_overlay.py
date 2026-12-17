import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from helpers import build_two_shots, cut, ffmpeg, make_trip, pmag
from typer.testing import CliRunner

from pocketmagpie import effects
from pocketmagpie.cli import app
from pocketmagpie.proxies import make_proxies
from pocketmagpie.render import render_step
from pocketmagpie.state import UserError, open_folder
from pocketmagpie.tools import run_tool

WIDTH, HEIGHT = 720, 1280
CENTRE = (HEIGHT // 2, WIDTH // 2)
FROM, TO = 7 / 30, 0.8


@pytest.fixture(scope="module")
def trip(tmp_path_factory):
    made = make_trip(tmp_path_factory.mktemp("Trip"), 640)
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
        patch.setattr("pocketmagpie.presets.HARDWARE", False)
        folder = open_folder(made)
        make_proxies(folder)
    return made


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def folder(tmp_path, home, trip):
    folder = open_folder(shutil.copytree(trip, tmp_path / "Trip"))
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
    assert "can't be read as a picture" in add(text).stderr
    video = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=d=0.2", video)
    assert "not a picture file" in add(video).stderr
    assert "is not a file" in add(tmp_path).stderr
    assert "is not a file" in add("/dev/null").stderr
    moving = tmp_path / "moving.png"
    ffmpeg("-f", "lavfi", "-i", "color=red:s=16x16:r=10:d=1", "-f", "apng", moving)
    assert "not a still" in add(moving).stderr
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
    canvas = effects.Canvas(1000, 500, 25, 1, 2, tmp_path / "cache")
    text = effects.find("overlay").make(
        canvas, "logo", 0.85, 0.1, 0.2, 0.5, 0.25, 0.5, 0
    )
    assert "scale=200:-1" in text
    assert "x='main_w*0.850000-overlay_w/2':y='main_h*0.100000-overlay_h/2'" in text
    assert "colorchannelmixer=aa=0.500000" in text
    assert "fade=t=in:st=1.000000:d=0.250000:alpha=1" in text
    assert "fade=t=out:st=1.500000:d=0.500000:alpha=1" in text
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
    outside = (int(HEIGHT * 0.75), int(WIDTH * 0.25) + 220)
    for n in (8, 15, 23):
        assert shown[n][inside][0] > 200 and shown[n][inside][1:].max() < 60
        assert shown[n][outside][1] > 30
    for n in (0, 6, 24, 30):
        assert shown[n][inside][1] > 30 or shown[n][inside][0] < 200
    square = shown[15][:, :, 0] > 200
    rows, columns = np.where(square)
    assert (rows.max() - rows.min() + 1, columns.max() - columns.min() + 1) == (
        pytest.approx(360, abs=4),
        pytest.approx(360, abs=4),
    )


def test_a_picture_keeps_its_own_shape(folder, monkeypatch, tmp_path):
    solid(tmp_path / "bar.png", size="40x10")
    add(tmp_path / "bar.png", "--name", "logo")
    build(folder, monkeypatch, overlay(width=0.5))
    rows, columns = np.where(frames()[15][:, :, 0] > 200)
    assert (rows.max() - rows.min() + 1, columns.max() - columns.min() + 1) == (
        pytest.approx(90, abs=4),
        pytest.approx(360, abs=4),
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
            effects.Canvas(720, 1280, 30, 0, 1, tmp_path),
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
    assert columns.max() - columns.min() + 1 == pytest.approx(255, abs=8)
    assert rows.max() - rows.min() + 1 == pytest.approx(255, abs=8)
