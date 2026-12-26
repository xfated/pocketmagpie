import tempfile
from pathlib import Path

import numpy as np
import pytest
from looks import look_frames, made_filter

EDGE = 128
BARE = {"ghosts": 0, "streak": 0, "ring": 0}


def drawn(edge: int = EDGE, **settings) -> np.ndarray:
    with tempfile.TemporaryDirectory() as cache:
        folder = Path(cache)
        frames = look_frames("flare", edge, "black", 1, cache=folder, **settings)
    return frames[0]


def ghosts_alone(**settings) -> np.ndarray:
    shared = {"streak": 0, "ring": 0, "size": 0.3} | settings
    with_them = drawn(**shared | {"ghosts": 5}).sum(axis=2)
    return np.clip(with_them - drawn(**shared | {"ghosts": 0}).sum(axis=2), 0, None)


def centre_of(light: np.ndarray) -> tuple[float, float]:
    rows, columns = np.indices(light.shape)
    total = light.sum()
    return (
        float((columns * light).sum() / total / EDGE),
        float((rows * light).sum() / total / EDGE),
    )


def test_the_light_is_white_at_its_heart_and_coloured_round_it():
    frame = drawn(x=0.5, y=0.5, size=0.6, strength=1, **BARE)
    assert (frame[EDGE // 2, EDGE // 2] >= 240).all()
    red, green, blue = frame[EDGE // 2, EDGE // 2 + 25]
    assert red > green > blue


@pytest.mark.parametrize(("x", "y"), [(0.2, 0.25), (0.8, 0.7)])
def test_ghosts_are_on_the_far_side_of_the_centre(x, y):
    found_x, found_y = centre_of(ghosts_alone(x=x, y=y))
    assert (found_x - 0.5) * (x - 0.5) < -0.02
    assert (found_y - 0.5) * (y - 0.5) < -0.02


def test_ghosts_move_the_other_way_from_the_light():
    left, _ = centre_of(ghosts_alone(x=0.2, y=0.3))
    right, _ = centre_of(ghosts_alone(x=0.35, y=0.3))
    assert right < left - 0.05


def test_the_seed_places_the_ghosts():
    assert (ghosts_alone(seed=1) == ghosts_alone(seed=1)).all()
    assert (ghosts_alone(seed=1) != ghosts_alone(seed=2)).any()


def test_the_streak_is_a_level_line_through_the_light():
    frame = drawn(x=0.5, y=0.5, size=0.2, **BARE | {"streak": 1}).sum(axis=2)
    middle = EDGE // 2
    assert frame[middle, middle + 45] > 60
    assert frame[middle, middle - 45] > 60
    assert frame[middle + 45, middle] <= 3


def test_the_ring_goes_round_the_light():
    bare = drawn(x=0.5, y=0.5, size=0.5, **BARE).sum(axis=2)
    ringed = drawn(x=0.5, y=0.5, size=0.5, **BARE | {"ring": 1}).sum(axis=2)
    added = (ringed - bare)[EDGE // 2, EDGE // 2 :]
    assert added.argmax() / EDGE == pytest.approx(0.4, abs=0.03)
    assert added.max() > 100


def test_the_flare_reaches_the_same_part_of_the_frame_at_two_sizes():
    reaches = []
    for edge in (128, 256):
        row = drawn(edge, x=0.5, y=0.5, size=0.4, **BARE)[edge // 2, edge // 2 :, 0]
        reaches.append(np.flatnonzero(row > 20)[-1] / edge)
    assert reaches[0] == pytest.approx(reaches[1], abs=0.02)


def test_no_strength_is_no_filter_at_all():
    assert made_filter("flare", 64, 64, strength=0) == "null"
