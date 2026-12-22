import numpy as np
import pytest
from looks import look_frames

from pocketmagpie.layers import rain

FPS = 30
SIZES = [(480, 270), (270, 480)]
GRID = 4


def looking(**changes) -> rain.Look:
    return rain.Look(
        **({"angle": 10, "speed": 2, "length": 0.05, "blur": 0, "seed": 0} | changes)
    )


def drawn(frame=0, size=(270, 480), density=0.5, opacity=1, **changes) -> np.ndarray:
    return rain.alpha(
        looking(**changes), rain.Moment(density, opacity), frame, size, FPS
    )


def test_rain_moves_on_every_frame():
    for frame in range(6):
        assert (drawn(frame) != drawn(frame + 1)).any()


def test_a_seed_gives_the_same_rain_and_another_seed_another():
    assert (drawn(seed=3) == drawn(seed=3)).all()
    assert (drawn(seed=3) != drawn(seed=4)).any()


def test_more_density_only_adds_drops():
    few, many = drawn(density=0.3), drawn(density=0.8)
    assert (few <= many).all()
    assert (few != many).any()


@pytest.mark.parametrize("angle", [-40, 0, 40])
def test_drops_fall_and_go_the_way_of_the_angle(angle):
    look = looking(angle=angle)
    before = rain.drops(look, 200, 10, (270, 480), FPS)
    after = rain.drops(look, 200, 11, (270, 480), FPS)
    step = np.median(after.head - before.head, axis=0)
    streak = np.median(before.head - before.tail, axis=0)
    assert step[1] > 0
    assert streak[1] > 0
    assert np.sign(round(step[0])) == np.sign(angle)
    assert np.sign(round(streak[0])) == np.sign(angle)


@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("angle", [-60, 0, 60])
def test_every_part_of_a_wide_and_a_tall_frame_gets_rain(size, angle):
    width, height = size
    seen = sum(drawn(frame, size, angle=angle).astype(int) for frame in range(4))
    rows, columns = height // GRID, width // GRID
    cells = seen[: rows * GRID, : columns * GRID].reshape(GRID, rows, GRID, columns)
    cells = cells.sum(axis=(1, 3))
    assert cells.min() > 0


def test_a_drop_that_leaves_comes_back_in_another_column():
    look = looking(speed=4)
    size = (270, 480)
    one_pass = int(1.2 * FPS)
    columns = {
        round(rain.drops(look, 1, frame, size, FPS).head[0, 0])
        for frame in range(0, 6 * one_pass, one_pass)
    }
    assert len(columns) > 3


def test_two_stretches_of_a_shot_agree_on_the_same_reel_frame(tmp_path):
    whole = look_frames("rain", 64, frames=8, cache=tmp_path / "a")
    later = look_frames("rain", 64, frames=3, first=5, cache=tmp_path / "b")
    assert (whole[5:] == later).all()
