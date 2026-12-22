import numpy as np
import pytest
from looks import layer_frames, look_frames

from pocketmagpie.layers import rain

FPS = 30
SIZES = [(480, 270), (270, 480)]
GRID = 4
INK_SIZES = [(540, 960), (2160, 3840)]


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


def ink(size, frames=6, **changes) -> float:
    return float(np.mean([drawn(n, size, **changes).mean() for n in range(frames)]))


def test_the_same_ink_per_area_falls_on_a_draft_and_on_4k():
    draft, big = (ink(size, density=0.5) for size in INK_SIZES)
    assert draft == pytest.approx(big, rel=0.15)


def test_a_drop_is_in_the_same_place_at_the_same_second_at_any_frame_rate():
    look = looking()
    slow = rain.drops(look, 100, 30, (270, 480), 30)
    fast = rain.drops(look, 100, 60, (270, 480), 60)
    assert np.allclose(slow.head, fast.head)


def test_a_higher_speed_moves_drops_further_and_a_longer_length_makes_longer_streaks():
    def step(speed):
        before = rain.drops(looking(speed=speed), 100, 10, (270, 480), FPS)
        after = rain.drops(looking(speed=speed), 100, 11, (270, 480), FPS)
        return np.median(after.head[:, 1] - before.head[:, 1])

    def streak(length):
        found = rain.drops(looking(length=length), 100, 10, (270, 480), FPS)
        return np.median(np.hypot(*(found.head - found.tail).T))

    assert step(4) == pytest.approx(2 * step(2), rel=0.1)
    assert streak(0.1) == pytest.approx(2 * streak(0.05), rel=0.1)


def test_a_larger_blur_spreads_the_streaks():
    sharp, soft = (drawn(blur=blur) for blur in (0, 0.01))
    assert (soft > 0).sum() > 1.5 * (sharp > 0).sum()


def test_a_layer_is_drawn_for_the_reel_frames_it_is_made_for(tmp_path):
    moments = [rain.Moment(0.5, 1)] * 3
    made = rain.layer(looking(), moments, 7, (64, 96), FPS, tmp_path)
    frames = layer_frames(made, (64, 96))
    for number, frame in enumerate(frames):
        assert (
            frame == rain.alpha(looking(), moments[0], 7 + number, (64, 96), FPS)
        ).all()


def test_rain_through_the_effect_changes_with_its_seed_and_angle_in_one_cache(tmp_path):
    def picture(**settings):
        return look_frames("rain", 64, frames=2, cache=tmp_path, **settings)

    base = picture(seed=1, angle=10)
    assert (base != picture(seed=2, angle=10)).any()
    assert (base != picture(seed=1, angle=-30)).any()
