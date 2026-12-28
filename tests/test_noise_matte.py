import subprocess

import numpy as np
import pytest
from pydantic import ValidationError

from pocketmagpie import mattes
from pocketmagpie.layers.noise import noise_table
from pocketmagpie.state import UserError
from pocketmagpie.tools import find_tool
from pocketmagpie.transitions.base import Window

FPS = 30
FRAMES = 11


def drawn(cache, shape=(90, 160), **settings):
    tool = mattes.MATTES["noise"]
    width, height = shape
    on = Window(width, height, FPS, FRAMES, cache)
    graph = tool.make(on, **dict(tool.settings.model_validate(settings)))
    command = [find_tool("ffmpeg"), "-v", "error", "-filter_complex", graph]
    command += ["-pix_fmt", "gray", "-f", "rawvideo", "-"]
    raw = subprocess.run(command, check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width).astype(float)


def opened(frames):
    return frames.mean(axis=(1, 2)) / 255


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"edge": 0},
        {"angle": 30, "spread": 0},
        {"x": 0.2, "y": 0.8, "edge": 0.05},
    ],
)
def test_the_open_share_is_the_progress_from_black_to_white(tmp_path, settings):
    frames = drawn(tmp_path, **settings)
    assert len(frames) == FRAMES
    assert frames[0].max() == 0
    assert frames[-1].min() == 255
    expected = np.linspace(0, 1, FRAMES)
    assert opened(frames)[3:8] == pytest.approx(expected[3:8], abs=0.04)


@pytest.mark.parametrize("edge", [0.3, 0.5])
def test_a_soft_edge_still_starts_black_is_half_open_half_way_and_ends_white(
    tmp_path, edge
):
    frames = drawn(tmp_path, edge=edge)
    assert frames[0].max() == 0
    assert frames[-1].min() == 255
    assert opened(frames)[5] == pytest.approx(0.5, abs=0.02)


def test_a_draft_and_a_final_show_the_same_pattern(tmp_path):
    small = drawn(tmp_path, (90, 160), edge=0)[5]
    large = drawn(tmp_path, (270, 480), edge=0)[5]
    shrunk = large.reshape(160, 3, 90, 3).mean(axis=(1, 3))
    assert np.abs(shrunk - small).mean() < 8


def test_another_seed_is_another_pattern(tmp_path):
    first, second = (drawn(tmp_path, seed=seed)[5] for seed in (1, 2))
    assert np.abs(first - second).mean() > 40


def test_bigger_blobs_change_less_from_pixel_to_pixel(tmp_path):
    fine, coarse = (
        drawn(tmp_path, (180, 320), detail=0, edge=0, size=size)[5]
        for size in (0.05, 0.6)
    )
    assert (
        np.abs(np.diff(fine, axis=1)).mean()
        > 2 * np.abs(np.diff(coarse, axis=1)).mean()
    )


def test_detail_adds_finer_structure(tmp_path):
    plain, busy = (
        drawn(tmp_path, (180, 320), edge=0, size=0.4, detail=detail)[5]
        for detail in (0, 1)
    )
    assert (
        np.abs(np.diff(busy, axis=1)).mean()
        > 1.3 * np.abs(np.diff(plain, axis=1)).mean()
    )


def test_a_soft_edge_has_greys(tmp_path):
    sharp, soft = (drawn(tmp_path, edge=edge)[5] for edge in (0, 0.4))
    greys = [((frame > 20) & (frame < 235)).mean() for frame in (sharp, soft)]
    assert greys[0] < 0.1
    assert greys[1] > 0.25


def test_spread_zero_with_an_angle_is_a_straight_wipe(tmp_path):
    frame = drawn(tmp_path, angle=0, spread=0, edge=0)[5]
    assert frame[:, :40].min() == 255
    assert frame[:, 50:].max() == 0


def test_spread_makes_the_front_ragged(tmp_path):
    ragged = drawn(tmp_path, angle=0, spread=0.3, edge=0)[5]
    edges = (ragged > 127).sum(axis=1)
    assert edges.std() > 3
    assert ragged[:, :20].mean() > 230
    assert ragged[:, -20:].mean() < 25


def test_from_a_point_it_opens_there_first(tmp_path):
    frame = drawn(tmp_path, x=0.2, y=0.8, spread=0.2)[2]
    assert frame[118:138, 8:28].mean() > 200
    assert frame[10:40, 60:85].mean() < 10


def test_a_saved_plane_is_used_again_and_is_sixteen_bit(tmp_path):
    drawn(tmp_path)
    [plane] = (tmp_path / "mattes").iterdir()
    made = plane.stat().st_mtime_ns
    drawn(tmp_path)
    assert [plane] == list((tmp_path / "mattes").iterdir())
    assert plane.stat().st_mtime_ns == made
    assert plane.read_bytes().split(b"\n")[2] == b"65535"


def test_a_linked_cache_folder_is_refused(tmp_path):
    state = tmp_path / ".pocketmagpie"
    (tmp_path / "elsewhere").mkdir()
    state.mkdir()
    (state / "cache").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(UserError, match="link"):
        noise_table(state / "cache", 9, 16, size=0.2, detail=0.5, seed=0)
    assert not list((tmp_path / "elsewhere").iterdir())


def test_two_of_them_fit_in_one_graph(tmp_path):
    tool = mattes.MATTES["noise"]
    chains = []
    for number in range(2):
        on = Window(64, 64, FPS, FRAMES, tmp_path, label=f"inset{number}")
        made = tool.make(on, **dict(tool.settings.model_validate({})))
        chains.append(f"{made}[out{number}]")
    command = [find_tool("ffmpeg"), "-v", "error", "-filter_complex"]
    command += [";".join(chains), "-map", "[out0]", "-f", "null", "-"]
    command += ["-map", "[out1]", "-f", "null", "-"]
    subprocess.run(command, check=True, capture_output=True)


@pytest.mark.parametrize(
    ("settings", "message"),
    [({"x": 0.5}, "both"), ({"x": 0.5, "y": 0.5, "angle": 0}, "angle")],
)
def test_half_a_point_or_a_point_with_an_angle_is_refused(settings, message):
    with pytest.raises((ValueError, ValidationError), match=message):
        mattes.check("noise", settings)


def change_over(picture, degrees, pixels=8):
    turned = np.radians(degrees)
    across, down = np.cos(turned), np.sin(turned)
    rows, columns = picture.shape
    y, x = np.mgrid[20 : rows - 20, 20 : columns - 20]
    moved = picture[
        np.round(y + pixels * down).astype(int),
        np.round(x + pixels * across).astype(int),
    ]
    return np.abs(moved - picture[y, x]).mean()


@pytest.mark.parametrize("angle", [0, 30, 45])
def test_stretch_draws_streaks_along_the_angle(tmp_path, angle):
    frame = drawn(tmp_path, (480, 270), angle=angle, spread=1, edge=0.5, stretch=8)[5]
    assert change_over(frame, angle + 90) > 3 * change_over(frame, angle)


def test_a_stretch_of_one_is_the_very_same_table(tmp_path):
    drawn(tmp_path, angle=30)
    drawn(tmp_path, angle=30, stretch=1)
    assert len(list((tmp_path / "mattes").iterdir())) == 1
    assert "stretch" not in mattes.check("noise", {"angle": 30})


def test_a_draft_and_a_final_show_the_same_streaks(tmp_path):
    settings = {"angle": 30, "edge": 0, "spread": 0.6, "stretch": 8}
    small = drawn(tmp_path, (90, 160), **settings)[5]
    large = drawn(tmp_path, (270, 480), **settings)[5]
    shrunk = large.reshape(160, 3, 90, 3).mean(axis=(1, 3))
    assert np.abs(shrunk - small).mean() < 8


def test_streaks_without_an_angle_are_refused():
    with pytest.raises((ValueError, ValidationError), match="Fix: give an angle"):
        mattes.check("noise", {"stretch": 4})
