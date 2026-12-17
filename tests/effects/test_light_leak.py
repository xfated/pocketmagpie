import numpy as np
import pytest
from contracts import checks
from looks import look_frames

from pocketmagpie import effects

SIZES = [64, 128]
WHERE_WITHIN = 0.04


def brightest_place(edge: int, **settings) -> tuple[float, float]:
    frame = look_frames("light_leak", edge, "black", frames=1, **settings)[0]
    row, column = np.unravel_index(frame.sum(axis=2).argmax(), frame.shape[:2])
    return (column + 0.5) / edge, (row + 0.5) / edge


@pytest.mark.parametrize("edge", SIZES)
@pytest.mark.parametrize(("x", "y"), [(0.5, 0.5), (0.3, 0.7)])
def test_the_brightest_point_is_at_x_and_y_at_two_sizes(edge, x, y):
    found_x, found_y = brightest_place(edge, x=x, y=y, size=0.4)
    assert found_x == pytest.approx(x, abs=WHERE_WITHIN)
    assert found_y == pytest.approx(y, abs=WHERE_WITHIN)


def test_the_glow_is_in_the_colour_and_fades_with_distance():
    frame = look_frames("light_leak", 64, "black", frames=1, colour="#ff0000")[0]
    assert frame[32, 32, 0] > 100
    assert frame[..., 1:].max() == 0
    assert frame[32, 32, 0] > frame[32, 5, 0]


def test_a_moving_leak_follows_its_keys(library):
    tool = effects.EFFECTS["light_leak"]
    on = checks.effect_canvas(library)
    covered = effects.covered_frames(on)
    keys = [
        {"at": covered[0] / checks.FPS, "value": 0.2},
        {"at": covered[-1] / checks.FPS, "value": 0.8},
    ]
    settings = checks.settings_of(tool, {"x": keys, "size": 0.3})
    frames = checks.run_effect(tool.make(on, **settings)).sum(axis=3)
    columns = [
        np.unravel_index(frames[n].argmax(), frames[n].shape)[1] for n in covered
    ]
    assert columns[0] < columns[-1]
